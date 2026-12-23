package com.ironcoreapps.snapvault.data

import android.content.Context
import android.content.SharedPreferences
import com.ironcoreapps.snapvault.core.AuthorizedTransport
import com.ironcoreapps.snapvault.core.CredentialKind
import com.ironcoreapps.snapvault.core.Credentials
import com.ironcoreapps.snapvault.core.GitHubTransport
import com.ironcoreapps.snapvault.core.KnownVersions
import com.ironcoreapps.snapvault.core.OkHttpGitHubTransport
import com.ironcoreapps.snapvault.core.RepoConfig
import com.ironcoreapps.snapvault.core.RepoSpec
import com.ironcoreapps.snapvault.core.SizeMath
import com.ironcoreapps.snapvault.core.TokenBroker
import com.ironcoreapps.snapvault.core.TokenSession

/** What is stored under "credentials". */
enum class CredentialStatus { NONE, MANUAL, GITHUB, GITHUB_LOGIN_REQUIRED }

/**
 * User settings. Repository, branch and size limit are plain preferences; the token (pasted, or from
 * "Sign in with GitHub" with its refresh token and expiry) goes through [CredentialVault] and is never
 * written to SharedPreferences in clear text.
 */
class Settings(context: Context) {

    private val prefs: SharedPreferences =
        context.getSharedPreferences("snapvault_settings", Context.MODE_PRIVATE)
    private val vault = CredentialVault(SharedPrefsStore(prefs), KeystoreCipher())

    /** `owner/repo` as typed by the user (normalized on save). */
    var repository: String
        get() = prefs.getString("repository", "").orEmpty()
        set(value) = prefs.edit().putString("repository", value.trim()).apply()

    var branch: String
        get() = prefs.getString("branch", DEFAULT_BRANCH)?.takeIf { it.isNotBlank() } ?: DEFAULT_BRANCH
        set(value) = prefs.edit().putString("branch", value.trim().ifEmpty { DEFAULT_BRANCH }).apply()

    /** Per-file size ceiling in MB (SPEC default 25; must match the Action's `max_file_mb`). */
    var maxFileMb: Int
        get() = prefs.getInt("max_file_mb", SizeMath.DEFAULT_MAX_FILE_MB).coerceAtLeast(1)
        set(value) = prefs.edit().putInt("max_file_mb", value.coerceAtLeast(1)).apply()

    val maxFileBytes: Long get() = SizeMath.limitBytes(maxFileMb)

    /** The current access token ("" when none). Setting it stores a pasted token (blank clears the login). */
    var token: String
        get() = vault.load()?.access.orEmpty()
        set(value) { vault.saveManual(value) }

    /** How the app is signed in right now; drives the settings screen. */
    val credentialStatus: CredentialStatus
        get() {
            val c = vault.load() ?: return CredentialStatus.NONE
            return when {
                c.kind == CredentialKind.MANUAL -> CredentialStatus.MANUAL
                c.needsLogin -> CredentialStatus.GITHUB_LOGIN_REQUIRED
                else -> CredentialStatus.GITHUB
            }
        }

    /** Stores the result of a finished device flow (replaces a pasted token). False if it could not be written. */
    fun saveGitHubLogin(credentials: Credentials): Boolean = vault.save(credentials)

    /** Local only: forgets the login. The queue is not touched and nothing is revoked on GitHub. */
    fun signOut() = vault.clear()

    /** Repository requests that renew the GitHub token by themselves (and repeat once after a 401). */
    fun transport(): GitHubTransport = transportWith(OkHttpGitHubTransport()).first

    /** The same, plus the [TokenSession] for user-level calls (repository list). */
    fun transportWith(raw: GitHubTransport): Pair<GitHubTransport, TokenSession> {
        val session = TokenSession(TokenBroker(vault, raw, GitHubApp.clientId))
        return AuthorizedTransport(raw, session) to session
    }

    /** Whether the app may look for new snapvault releases. */
    var checkUpdates: Boolean
        get() = prefs.getBoolean("check_updates", true)
        set(value) = prefs.edit().putBoolean("check_updates", value).apply()

    /** Epoch seconds of the last look for a release, successful or not. */
    var lastUpdateCheck: Long
        get() = prefs.getLong("last_update_check", 0)
        set(value) = prefs.edit().putLong("last_update_check", value).apply()

    /** Result of the last check. The repository version only counts for the repository it was read from. */
    var knownVersions: KnownVersions
        get() = KnownVersions(
            prefs.getString("latest_release", null),
            prefs.getString("repository_version", null)
                ?.takeIf { prefs.getString("repository_version_of", null) == target },
        )
        set(value) = prefs.edit()
            .putString("latest_release", value.latest)
            .putString("repository_version", value.repository)
            .putString("repository_version_of", target)
            .apply()

    private val target: String get() = "$repository@$branch"

    /** Complete configuration, or null while repository or token is missing/invalid. */
    fun config(): RepoConfig? {
        val (owner, repo) = RepoSpec.parse(repository) ?: return null
        val token = vault.load()?.access ?: return null
        if (!RepoSpec.isValidBranch(branch)) return null
        return RepoConfig(owner, repo, branch, token)
    }

    val isConfigured: Boolean get() = config() != null

    companion object {
        const val DEFAULT_BRANCH = "main"
    }
}
