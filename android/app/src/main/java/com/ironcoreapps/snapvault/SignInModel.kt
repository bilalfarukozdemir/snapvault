package com.ironcoreapps.snapvault

import android.app.Application
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.ironcoreapps.snapvault.core.DeviceFlow
import com.ironcoreapps.snapvault.core.LOG_TAG
import com.ironcoreapps.snapvault.core.OkHttpGitHubTransport
import com.ironcoreapps.snapvault.core.RepoAccess
import com.ironcoreapps.snapvault.core.RepoChoice
import com.ironcoreapps.snapvault.core.RepoPicker
import com.ironcoreapps.snapvault.core.SignInFlow
import com.ironcoreapps.snapvault.core.SignInState
import com.ironcoreapps.snapvault.core.UploadWorker
import com.ironcoreapps.snapvault.data.CredentialStatus
import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.GitHubApp
import com.ironcoreapps.snapvault.data.QueueStore
import com.ironcoreapps.snapvault.data.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

sealed interface RepoListState {
    object None : RepoListState
    object Loading : RepoListState
    data class Found(val repos: List<RepoChoice>) : RepoListState
    object NoInstallation : RepoListState
    object NoRepositories : RepoListState
    data class Failed(val kind: FailureKind, val detail: String) : RepoListState
}

/**
 * The sign-in flow, the repository list and what is stored about both. It lives in a ViewModel so that
 * polling continues while the user is in the browser and across screen rotation (a process kill ends the
 * flow: the code expires and the user starts again).
 */
class SignInModel(application: Application) : AndroidViewModel(application) {

    private val context get() = getApplication<Application>()
    private val settings = Settings(application)

    var state by mutableStateOf<SignInState>(SignInState.Idle)
        private set
    var repos by mutableStateOf<RepoListState>(RepoListState.None)
        private set
    var status by mutableStateOf(CredentialStatus.NONE)
        private set

    /** Repository and token are both there: captures can be sent. */
    var configured by mutableStateOf(false)
        private set

    /** The repository in the settings, not what is being typed. */
    var savedRepository by mutableStateOf("")
        private set

    /** Whether the GitHub login reaches [savedRepository]. */
    val access: RepoAccess
        get() = RepoAccess.of(
            savedRepository,
            when (val list = repos) {
                is RepoListState.Found -> list.repos
                RepoListState.NoInstallation, RepoListState.NoRepositories -> emptyList()
                else -> null
            },
        )

    private val signedIn get() = status == CredentialStatus.GITHUB || status == CredentialStatus.GITHUB_WAITING

    /** The user went to GitHub to install the app: when they come back the list is read again. */
    private var awaitingInstall = false
    private var listing: Job? = null
    private val flow by lazy {
        SignInFlow(
            scope = viewModelScope,
            device = DeviceFlow(OkHttpGitHubTransport(), GitHubApp.clientId),
            store = settings::saveGitHubLogin,
            changed = { state = it },
            signedIn = {
                Log.d(LOG_TAG, "signed in with GitHub")
                reload()
                loadRepos() // the queue starts only once the saved repository is seen in the list
            },
        )
    }

    init {
        reload()
    }

    /** Re-reads what is stored (screen opened, settings saved, signed in or out, login found dead). */
    fun reload() {
        status = settings.credentialStatus
        configured = settings.isConfigured
        savedRepository = settings.repository
        if (status == CredentialStatus.NONE || status == CredentialStatus.MANUAL) {
            listing?.cancel()
            repos = RepoListState.None
        }
    }

    /** Settings is being opened: show what is stored now, and look again if repositories were missing. */
    fun settingsOpened() {
        reload()
        if (repos != RepoListState.Loading && (repos !is RepoListState.Found || access == RepoAccess.MISSING)) loadRepos()
    }

    fun signIn() {
        if (GitHubApp.enabled) flow.start()
    }

    fun cancel() = flow.cancel()

    /** Forgets the login on this phone only. The queue and a pasted token stay as they are. */
    fun signOut() {
        flow.cancel()
        listing?.cancel()
        repos = RepoListState.None
        settings.signOut()
        reload()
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
        if (!signedIn) return
        listing?.cancel()
        repos = RepoListState.Loading
        listing = viewModelScope.launch {
            val result = withContext(Dispatchers.IO) {
                val raw = OkHttpGitHubTransport()
                RepoPicker.load(settings.loginSession(raw), raw)
            }
            ensureActive()
            repos = when (result) {
                is RepoPicker.Result.Found -> RepoListState.Found(result.repos)
                RepoPicker.Result.NoInstallation -> RepoListState.NoInstallation
                RepoPicker.Result.NoRepositories -> RepoListState.NoRepositories
                is RepoPicker.Result.Failed -> RepoListState.Failed(result.kind, result.detail)
            }
            if (useLogin() && access == RepoAccess.GRANTED) {
                withContext(Dispatchers.IO) {
                    // Captures that failed for lack of access or a bad token go out with this login.
                    QueueStore(context).requeueConfigErrors()
                    UploadWorker.start(context)
                }
            }
        }
    }

    /**
     * Re-reads what is stored and lets a waiting login take over from the pasted token once it reaches the
     * saved repository. False while a login is still waiting.
     */
    fun useLogin(): Boolean {
        reload() // also: a refresh during the listing may have found the login dead
        if (status == CredentialStatus.GITHUB_WAITING && access == RepoAccess.GRANTED) {
            settings.useWaitingLogin()
            reload()
        }
        return status != CredentialStatus.GITHUB_WAITING
    }
}
