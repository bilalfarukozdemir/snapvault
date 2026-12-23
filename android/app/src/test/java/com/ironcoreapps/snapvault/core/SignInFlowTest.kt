package com.ironcoreapps.snapvault.core

import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Cancelling while a request is on its way. `runBlocking` plays the main thread, requests run on IO. */
class SignInFlowTest {

    private val transport = FakeTransport()
    private val states = mutableListOf<SignInState>()
    private val stored = mutableListOf<Credentials>()
    private var storeWorks = true
    private var signedIn = 0

    private fun CoroutineScope.flow() = SignInFlow(
        scope = this,
        device = DeviceFlow(transport, "Iv1.testclient"),
        store = { if (storeWorks) stored += it; storeWorks },
        changed = { states += it },
        signedIn = { signedIn++ },
        pause = {},
    )

    private fun code(userCode: String) = Reply.Http(
        200,
        "{\"device_code\":\"secret-$userCode\",\"user_code\":\"$userCode\",\"expires_in\":900,\"interval\":5}",
    )

    private val grant = Reply.Http(200, "{\"access_token\":\"ghu_granted123456789012\"}")

    /** An answer that stays on its way until [release]. */
    private class Held(private val reply: Reply) {
        val asked = CountDownLatch(1)
        private val released = CountDownLatch(1)
        fun answer(): Reply { asked.countDown(); released.await(10, TimeUnit.SECONDS); return reply }
        fun release() = released.countDown()
    }

    private suspend fun until(condition: () -> Boolean) = withTimeout(10_000) { while (!condition()) delay(2) }

    private fun waitingFor(userCode: String) = SignInState.Waiting(userCode, DeviceFlow.DEFAULT_VERIFICATION_URI)

    @Test
    fun aFinishedSignInIsStoredThenAnnounced() = runBlocking {
        transport.oauthHandler = { n, _, _ -> if (n == 0) code("AAAA") else grant }
        flow().start()
        until { signedIn == 1 }
        assertEquals(listOf(SignInState.Starting, waitingFor("AAAA"), SignInState.Idle), states)
        assertEquals("ghu_granted123456789012", stored.single().access)
    }

    @Test
    fun aCodeThatArrivesAfterCancelIsNotShown() {
        val held = Held(code("LATE"))
        transport.oauthHandler = { _, _, _ -> held.answer() }
        runBlocking { // returns only when the cancelled flow is completely over
            val flow = flow()
            flow.start()
            until { held.asked.count == 0L }
            flow.cancel()
            held.release()
        }
        assertEquals(listOf(SignInState.Starting, SignInState.Idle), states)
        assertEquals("nobody polls for it either", 1, transport.oauthRequests.size)
    }

    @Test
    fun anImmediateRestartNeverShowsTheOldCode() {
        val held = Held(code("OLD"))
        val approval = Held(grant)
        transport.oauthHandler = { n, _, _ -> when (n) { 0 -> held.answer(); 1 -> code("NEW"); else -> approval.answer() } }
        runBlocking {
            val flow = flow()
            flow.start()
            until { held.asked.count == 0L }
            flow.cancel()
            flow.start()
            until { approval.asked.count == 0L }
            held.release() // the old answer comes in while the new code is on screen
            delay(50)
            assertEquals(waitingFor("NEW"), states.last())
            approval.release()
        }
        assertFalse(states.contains(waitingFor("OLD")))
        assertEquals(1, stored.size)
        assertEquals(1, signedIn)
    }

    @Test
    fun anApprovalThatArrivesAfterCancelIsNotStored() {
        val held = Held(grant)
        transport.oauthHandler = { n, _, _ -> if (n == 0) code("AAAA") else held.answer() }
        runBlocking {
            val flow = flow()
            flow.start()
            until { held.asked.count == 0L }
            flow.cancel()
            held.release()
        }
        assertTrue(stored.isEmpty())
        assertEquals(0, signedIn)
        assertEquals(SignInState.Idle, states.last())
    }

    @Test
    fun aLoginThatCannotBeStoredIsItsOwnProblem() = runBlocking {
        storeWorks = false
        transport.oauthHandler = { n, _, _ -> if (n == 0) code("AAAA") else grant }
        flow().start()
        until { states.last() is SignInState.Failed }
        assertEquals(DeviceFlow.Problem.NOT_STORED, (states.last() as SignInState.Failed).problem)
        assertEquals(0, signedIn)
    }
}
