package com.ironcoreapps.snapvault

import android.app.Application
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.ironcoreapps.snapvault.core.DeviceFlow
import com.ironcoreapps.snapvault.core.GitHubAppLinks
import com.ironcoreapps.snapvault.core.LOG_TAG
import com.ironcoreapps.snapvault.core.OkHttpGitHubTransport
import com.ironcoreapps.snapvault.core.RepoChoice
import com.ironcoreapps.snapvault.core.RepoPicker
import com.ironcoreapps.snapvault.core.UploadWorker
import com.ironcoreapps.snapvault.data.CredentialStatus
import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.GitHubApp
import com.ironcoreapps.snapvault.data.QueueStore
import com.ironcoreapps.snapvault.data.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Where "Sign in with GitHub" stands. Nothing secret lives here: the device code stays in [SignInModel]. */
sealed interface SignInState {
    object Idle : SignInState
    object Starting : SignInState

    /** The user has to type [userCode] at [verificationUri]. */
    data class Waiting(val userCode: String, val verificationUri: String) : SignInState
    data class Failed(val problem: DeviceFlow.Problem, val detail: String) : SignInState
}

sealed interface RepoListState {
    object None : RepoListState
    object Loading : RepoListState
    data class Found(val repos: List<RepoChoice>) : RepoListState
    object NoInstallation : RepoListState
    object NoRepositories : RepoListState
    data class Failed(val kind: FailureKind, val detail: String) : RepoListState
}

/**
 * The sign-in flow and the repository list. It lives in a ViewModel so that polling continues while the
 * user is in the browser and across screen rotation (a process kill ends the flow: the code expires and
 * the user starts again).
 */
class SignInModel(application: Application) : AndroidViewModel(application) {

    var state by mutableStateOf<SignInState>(SignInState.Idle)
        private set
    var repos by mutableStateOf<RepoListState>(RepoListState.None)
        private set
    var status by mutableStateOf(CredentialStatus.NONE)
        private set

    /** The user went to GitHub to install the app: when they come back the list is read again. */
    private var awaitingInstall = false
    private var flow: Job? = null
    private var listing: Job? = null
    private val context get() = getApplication<Application>()

    init {
        reload()
    }

    /** Re-reads what is stored (after a save, a sign-out or a token refresh that needed a new login). */
    fun reload() {
        status = Settings(context).credentialStatus
    }

    fun signIn() {
        if (!GitHubApp.enabled || state is SignInState.Starting || state is SignInState.Waiting) return
        state = SignInState.Starting
        flow = viewModelScope.launch {
            val outcome = withContext(Dispatchers.IO) { run() }
            state = outcome
            if (outcome == SignInState.Idle) {
                reload()
                loadRepos()
            }
        }
    }

    /** Runs the whole flow on an IO thread; returns Idle when the user is signed in. */
    private suspend fun run(): SignInState {
        val device = DeviceFlow(OkHttpGitHubTransport(), GitHubApp.clientId)
        val code = when (val started = device.start()) {
            is DeviceFlow.Start.Failed -> return SignInState.Failed(started.problem, started.detail)
            is DeviceFlow.Start.Ok -> started.code
        }
        state = SignInState.Waiting(code.userCode, GitHubAppLinks.safeVerificationUri(code.verificationUri))
        return when (val done = device.await(code) { seconds -> delay(seconds * 1000) }) {
            is DeviceFlow.Final.Failed -> SignInState.Failed(done.problem, done.detail)
            is DeviceFlow.Final.Granted -> {
                val settings = Settings(context)
                if (!settings.saveGitHubLogin(done.credentials)) {
                    SignInState.Failed(DeviceFlow.Problem.REJECTED, "could not store the sign-in")
                } else {
                    // Captures that failed with "bad token" go out again with the new login.
                    QueueStore(context).requeueConfigErrors()
                    UploadWorker.start(context)
                    Log.d(LOG_TAG, "signed in with GitHub")
                    SignInState.Idle
                }
            }
        }
    }

    fun cancel() {
        flow?.cancel()
        flow = null
        state = SignInState.Idle
    }

    fun dismissError() {
        if (state is SignInState.Failed) state = SignInState.Idle
    }

    /** Forgets the login on this phone only. The queue stays as it is. */
    fun signOut() {
        cancel()
        listing?.cancel()
        viewModelScope.launch {
            withContext(Dispatchers.IO) { Settings(context).signOut() }
            repos = RepoListState.None
            reload()
        }
    }

    /** The user is on the way to GitHub's installation page. */
    fun installStarted() {
        awaitingInstall = true
    }

    /** Back in the app: refresh the list after a visit to the installation page. */
    fun resumed() {
        if (awaitingInstall) {
            awaitingInstall = false
            loadRepos()
        }
    }

    fun loadRepos() {
        if (status == CredentialStatus.NONE || status == CredentialStatus.MANUAL) return
        listing?.cancel()
        repos = RepoListState.Loading
        listing = viewModelScope.launch {
            val result = withContext(Dispatchers.IO) {
                val raw = OkHttpGitHubTransport()
                val (_, session) = Settings(context).transportWith(raw)
                RepoPicker.load(session, raw)
            }
            repos = when (result) {
                is RepoPicker.Result.Found -> RepoListState.Found(result.repos)
                RepoPicker.Result.NoInstallation -> RepoListState.NoInstallation
                RepoPicker.Result.NoRepositories -> RepoListState.NoRepositories
                is RepoPicker.Result.Failed -> RepoListState.Failed(result.kind, result.detail)
            }
            reload() // a refresh during the listing may have found the login dead
        }
    }
}
