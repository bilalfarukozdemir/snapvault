package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.AesGcmTestCipher
import com.ironcoreapps.snapvault.data.CredentialVault
import com.ironcoreapps.snapvault.data.MapStore
import com.ironcoreapps.snapvault.data.SecretCipher
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * A renewal that is being written while the user signs out, signs in or pastes a token. The other action
 * starts exactly while the renewed record is encrypted (slow on a real Keystore) and uses its own
 * [CredentialVault], like the activity and the worker do.
 */
class TokenRaceTest {

    private val now = 10_000L
    private val old = Credentials(CredentialKind.GITHUB, "ghu_OLD0000000000000000", "ghr_OLD0000000000000000", now - 1)
    private val fresh = Credentials(CredentialKind.GITHUB, "ghu_FRESH00000000000000", "ghr_FRESH00000000000000", now + 28_800)

    private val store = MapStore()
    private val realCipher = AesGcmTestCipher()
    private val transport = FakeTransport()

    private var duringEncrypt: (() -> Unit)? = null
    private var other: Thread? = null

    private val slowCipher = object : SecretCipher {
        override fun encrypt(plain: ByteArray): ByteArray {
            duringEncrypt?.let { action ->
                duringEncrypt = null
                other = thread { action() }.also { it.join(300) } // done by then only if no lock protects the write
            }
            return realCipher.encrypt(plain)
        }

        override fun decrypt(blob: ByteArray): ByteArray = realCipher.decrypt(blob)
    }

    private val workerVault = CredentialVault(store, slowCipher)
    private val screenVault = CredentialVault(store, realCipher)
    private val broker = TokenBroker(workerVault, transport, "Iv1.testclient", now = { now })

    private val grant = Reply.Http(
        200,
        "{\"access_token\":\"ghu_NEW0000000000000000\",\"refresh_token\":\"ghr_NEW0000000000000000\",\"expires_in\":28800}",
    )

    private fun renewWhile(reply: Reply, action: () -> Unit) {
        screenVault.save(old)
        transport.oauthHandler = { _, _, _ -> reply }
        duringEncrypt = action
        broker.current()
        other!!.join(5_000)
        assertFalse(other!!.isAlive)
    }

    @Test
    fun aSignOutIsNotUndoneByARenewalBeingWritten() {
        renewWhile(grant) { screenVault.clear() }
        assertNull(screenVault.load())
    }

    @Test
    fun aNewLoginIsNotOverwrittenByARenewalBeingWritten() {
        renewWhile(grant) { screenVault.save(fresh) }
        assertEquals(fresh, screenVault.load())
    }

    @Test
    fun aPastedTokenIsNotOverwrittenByARenewalBeingWritten() {
        renewWhile(grant) { screenVault.saveManual("github_pat_pasted0123456789") }
        assertEquals(CredentialKind.MANUAL, screenVault.load()?.kind)
    }

    @Test
    fun aNewLoginIsNotMarkedDeadByTheOldOne() {
        renewWhile(Reply.Http(200, "{\"error\":\"bad_refresh_token\"}")) { screenVault.save(fresh) }
        assertEquals(fresh, screenVault.load())
    }

    @Test
    fun signingOutDoesNotWaitForTheNetwork() {
        screenVault.save(old)
        var finishedDuringRequest = false
        transport.oauthHandler = { _, _, _ ->
            val signOut = thread { screenVault.clear() }
            signOut.join(5_000)
            finishedDuringRequest = !signOut.isAlive
            grant
        }
        assertEquals(TokenBroker.Result.NoCredentials, broker.current())
        assertEquals(true, finishedDuringRequest)
        assertNull(screenVault.load())
    }
}
