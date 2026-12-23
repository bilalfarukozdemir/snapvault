package com.ironcoreapps.snapvault.core

import kotlin.coroutines.CoroutineContext
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Where "Sign in with GitHub" stands. Nothing secret lives here: the device code stays in [SignInFlow]. */
sealed interface SignInState {
    object Idle : SignInState
    object Starting : SignInState

    /** The user has to type [userCode] at [verificationUri]. */
    data class Waiting(val userCode: String, val verificationUri: String) : SignInState
    data class Failed(val problem: DeviceFlow.Problem, val detail: String) : SignInState
}

/**
 * Runs one [DeviceFlow] at a time and can be cancelled at any moment.
 *
 * A request that is already on its way cannot be called back, so its answer may arrive after [cancel] or
 * even after the next [start]. Therefore only the requests run on [io]; every state change and [store] run
 * in [scope] (one thread, the one that calls [start] and [cancel]) and only while their own flow is active.
 */
class SignInFlow(
    private val scope: CoroutineScope,
    private val device: DeviceFlow,
    /** Keeps the login; false when it could not be written. */
    private val store: (Credentials) -> Boolean,
    private val changed: (SignInState) -> Unit,
    private val signedIn: () -> Unit,
    private val io: CoroutineContext = Dispatchers.IO,
    private val pause: suspend (Long) -> Unit = { seconds -> delay(seconds * 1000) },
) {
    private var state: SignInState = SignInState.Idle
    private var job: Job? = null

    fun start() {
        if (state is SignInState.Starting || state is SignInState.Waiting) return
        move(SignInState.Starting)
        job = scope.launch {
            val started = withContext(io) { device.start() }
            ensureActive()
            val code = when (started) {
                is DeviceFlow.Start.Failed -> return@launch move(SignInState.Failed(started.problem, started.detail))
                is DeviceFlow.Start.Ok -> started.code
            }
            move(SignInState.Waiting(code.userCode, GitHubAppLinks.safeVerificationUri(code.verificationUri)))
            val done = withContext(io) { device.await(code, pause) }
            ensureActive()
            when (done) {
                is DeviceFlow.Final.Failed -> move(SignInState.Failed(done.problem, done.detail))
                is DeviceFlow.Final.Granted ->
                    if (store(done.credentials)) {
                        move(SignInState.Idle)
                        signedIn()
                    } else {
                        move(SignInState.Failed(DeviceFlow.Problem.NOT_STORED, ""))
                    }
            }
        }
    }

    /** Ends the flow (or clears a shown error). Whatever GitHub still answers is ignored. */
    fun cancel() {
        job?.cancel()
        job = null
        move(SignInState.Idle)
    }

    private fun move(next: SignInState) {
        state = next
        changed(next)
    }
}
