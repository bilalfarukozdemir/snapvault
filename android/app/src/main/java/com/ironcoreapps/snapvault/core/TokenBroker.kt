package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind

/**
 * Hands out the access token and renews it when it is about to expire.
 *
 * Several callers can ask at the same moment (UploadWorker, ProcessingCheck, UpdateCheck, the connection
 * test), so renewing is serialized by one lock for the whole process: whoever gets it first renews, the
 * others look at the stored record again and find a fresh token. A GitHub refresh token works once (the
 * answer carries a new one), so two parallel renewals would kill the login.
 *
 * Rules:
 * - The new pair is written to the store **before** it is used; if it cannot be written the token is not
 *   handed out.
 * - Network trouble and 5xx are [Result.Transient]: nothing is deleted, the caller retries later.
 * - Only GitHub's definite `bad_refresh_token` makes [Result.LoginRequired]; the record is kept (flagged).
 * - Any other definite refusal (wrong client id, …) is [Result.Refused]: retrying cannot help, the record stays.
 * - A pasted token is returned as is and is never renewed.
 */
class TokenBroker(
    private val store: CredentialStore,
    private val transport: GitHubTransport,
    private val clientId: String,
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
) {

    sealed interface Result {
        /** [refreshable]: a 401 may be answered by renewing once; false for pasted tokens. */
        class Token(val value: String, val refreshable: Boolean) : Result {
            override fun toString(): String = "Token(value=<redacted>, refreshable=$refreshable)"
        }

        object NoCredentials : Result
        object LoginRequired : Result
        data class Transient(val detail: String) : Result
        data class Refused(val detail: String) : Result
    }

    /** The token to use right now; renews first when it expires within [MARGIN_SECONDS]. */
    fun current(): Result {
        val first = store.load() ?: return Result.NoCredentials
        if (!needsRenewal(first)) return ready(first)
        return synchronized(LOCK) { resolve(force = false, rejected = null, depth = 0) }
    }

    /**
     * The server answered 401 for [rejected]. If someone has renewed in the meantime the new token is
     * returned without a request; otherwise the token is renewed. Meant for [CredentialKind.GITHUB] only.
     */
    fun afterRejected(rejected: String): Result = synchronized(LOCK) { resolve(force = true, rejected = rejected, depth = 0) }

    private fun ready(c: Credentials): Result = when {
        c.kind == CredentialKind.GITHUB && c.needsLogin -> Result.LoginRequired
        else -> Result.Token(c.access, refreshable = c.kind == CredentialKind.GITHUB && c.refresh != null)
    }

    private fun needsRenewal(c: Credentials): Boolean =
        c.kind == CredentialKind.GITHUB && !c.needsLogin && c.refresh != null &&
            c.expiresAt != null && now() >= c.expiresAt - MARGIN_SECONDS

    /** Runs under [LOCK]. Re-reads the store: the record may have changed while waiting for the lock. */
    private fun resolve(force: Boolean, rejected: String?, depth: Int): Result {
        val c = store.load() ?: return Result.NoCredentials
        if (c.kind != CredentialKind.GITHUB || c.needsLogin) return ready(c)
        val renew = if (force) rejected == null || c.access == rejected else needsRenewal(c)
        if (!renew) return ready(c) // another caller already renewed
        val refresh = c.refresh ?: return markLoginRequired(c)
        if (depth >= MAX_DEPTH) return Result.Transient("credentials changed while renewing")

        val reply = transport.postOAuth(
            DeviceFlow.TOKEN_PATH,
            mapOf("client_id" to clientId, "grant_type" to "refresh_token", "refresh_token" to refresh),
        )
        return when (val parsed = OAuthReply.parse(reply)) {
            is OAuthReply.Parsed.Transient -> Result.Transient("renewing the GitHub sign-in: ${parsed.detail}")
            is OAuthReply.Parsed.Rejected -> Result.Refused(parsed.detail)
            is OAuthReply.Parsed.Fields -> {
                val fields = parsed.map
                val error = OAuthReply.error(fields)
                when {
                    error == "bad_refresh_token" -> markLoginRequired(c)
                    error in TEMPORARY_ERRORS -> Result.Transient("renewing the GitHub sign-in: $error")
                    error != null -> Result.Refused(OAuthReply.describe(fields, refresh, c.access))
                    else -> {
                        val renewed = OAuthReply.credentials(fields, now(), keepRefresh = refresh)
                            ?: return Result.Transient("renewing the GitHub sign-in: unexpected answer")
                        saveRenewed(c, renewed, force, rejected, depth)
                    }
                }
            }
        }
    }

    /** Saves [renewed] only if the record is still the one it was made from (no login/logout in between). */
    private fun saveRenewed(old: Credentials, renewed: Credentials, force: Boolean, rejected: String?, depth: Int): Result {
        return when (store.replaceIf(old, renewed)) {
            Replaced.DONE -> ready(renewed)
            Replaced.CHANGED -> resolve(force, rejected, depth + 1) // signed in again or out meanwhile: start over
            // The old refresh token is already spent; the next renewal will say so and ask for a new login.
            Replaced.NOT_WRITTEN -> Result.Transient("could not store the renewed GitHub sign-in")
        }
    }

    private fun markLoginRequired(c: Credentials): Result {
        store.replaceIf(c, c.copy(needsLogin = true))
        return Result.LoginRequired
    }

    companion object {
        /** Renew this long before the stated expiry: a big upload must not start with a token about to die. */
        const val MARGIN_SECONDS = 300L
        private const val MAX_DEPTH = 2

        /** OAuth errors that pass by themselves; every other one needs the user. */
        private val TEMPORARY_ERRORS = setOf("server_error", "temporarily_unavailable", "slow_down")

        /** One lock for the whole process; every [TokenBroker] instance shares it. */
        private val LOCK = Any()
    }
}

/**
 * Runs GitHub requests with the current token: renews before the request when the token is about to
 * expire, and answers a 401 with one renewal and one repeat (never for pasted tokens, never twice).
 */
class TokenSession(private val broker: TokenBroker) {

    fun call(request: (token: String) -> Reply): Reply {
        val first = when (val result = broker.current()) {
            is TokenBroker.Result.Token -> result
            TokenBroker.Result.NoCredentials -> return LOGIN_REQUIRED
            TokenBroker.Result.LoginRequired -> return LOGIN_REQUIRED
            is TokenBroker.Result.Transient -> return Reply.NetworkError(result.detail)
            is TokenBroker.Result.Refused -> return Reply.SignInRefused(result.detail)
        }
        val reply = request(first.value)
        if (!first.refreshable || reply !is Reply.Http || reply.code != 401) return reply
        return when (val again = broker.afterRejected(first.value)) {
            is TokenBroker.Result.Token -> request(again.value)
            TokenBroker.Result.NoCredentials -> reply
            TokenBroker.Result.LoginRequired -> LOGIN_REQUIRED
            is TokenBroker.Result.Transient -> Reply.NetworkError(again.detail)
            is TokenBroker.Result.Refused -> Reply.SignInRefused(again.detail)
        }
    }

    private companion object {
        /** Classified as BAD_TOKEN: the queue is kept and re-queued after the next sign-in. */
        val LOGIN_REQUIRED = Reply.Http(401, "{\"message\":\"GitHub sign-in needed\"}")
    }
}

/**
 * [GitHubTransport] that puts the session's current token on every repository request, so a long
 * upload keeps working across a token expiry. The user-level calls (installations, OAuth) are passed
 * through: they take an explicit token and are run through a [TokenSession] by their caller.
 */
class AuthorizedTransport(
    private val inner: GitHubTransport,
    private val session: TokenSession,
) : GitHubTransport {

    override fun putFile(config: RepoConfig, path: String, payload: Payload, message: String): Reply =
        session.call { inner.putFile(config.copy(token = it), path, payload, message) }

    override fun getContents(config: RepoConfig, path: String): Reply =
        session.call { inner.getContents(config.copy(token = it), path) }

    override fun getRepository(config: RepoConfig): Reply =
        session.call { inner.getRepository(config.copy(token = it)) }

    override fun getBranch(config: RepoConfig): Reply =
        session.call { inner.getBranch(config.copy(token = it)) }

    override fun getLatestRelease(): Reply = inner.getLatestRelease()

    override fun postOAuth(path: String, form: Map<String, String>): Reply = inner.postOAuth(path, form)

    override fun getInstallations(token: String, page: Int): Reply = inner.getInstallations(token, page)

    override fun getInstallationRepositories(token: String, installationId: Long, page: Int): Reply =
        inner.getInstallationRepositories(token, installationId, page)
}

/** One repository the signed-in user may send captures to. */
data class RepoChoice(val fullName: String, val defaultBranch: String, val isPrivate: Boolean)

/** Whether the GitHub login can send to the saved repository, judged by the list of its repositories. */
enum class RepoAccess {
    /** No repository saved, or the list is not known (loading, failed). */
    UNKNOWN,
    GRANTED,
    MISSING;

    companion object {
        /** [choices] is null while the list is not known; empty when the app reaches no repository. */
        fun of(savedRepository: String, choices: List<RepoChoice>?): RepoAccess {
            val (owner, repo) = RepoSpec.parse(savedRepository) ?: return UNKNOWN
            if (choices == null) return UNKNOWN
            return if (choices.any { it.fullName.equals("$owner/$repo", ignoreCase = true) }) GRANTED else MISSING
        }
    }
}

/** Lists the repositories of the GitHub App's installations (the step after signing in). */
object RepoPicker {

    sealed interface Result {
        data class Found(val repos: List<RepoChoice>) : Result

        /** The app is not installed anywhere yet: send the user to the installation page. */
        object NoInstallation : Result

        /** Installed, but no repository selected for it. */
        object NoRepositories : Result
        data class Failed(val kind: FailureKind, val detail: String) : Result
    }

    private const val MAX_PAGES = 10
    private const val FALLBACK_BRANCH = "main"

    fun load(session: TokenSession, transport: GitHubTransport): Result {
        val installations = ArrayList<Long>()
        for (page in 1..MAX_PAGES) {
            val reply = session.call { transport.getInstallations(it, page) }
            val body = when (val outcome = ErrorClassifier.classify(reply)) {
                Outcome.Success -> (reply as Reply.Http).body
                is Outcome.Retry -> return Result.Failed(outcome.kind, outcome.detail)
                is Outcome.Fatal -> return Result.Failed(outcome.kind, outcome.detail)
            }
            val items = items(body, "installations") ?: return unreadable()
            items.mapNotNullTo(installations) { (it["id"] as? Number)?.toLong() }
            if (items.size < OkHttpGitHubTransport.PAGE_SIZE) break
        }
        if (installations.isEmpty()) return Result.NoInstallation

        val repos = LinkedHashMap<String, RepoChoice>()
        for (id in installations.distinct()) {
            for (page in 1..MAX_PAGES) {
                val reply = session.call { transport.getInstallationRepositories(it, id, page) }
                val body = when (val outcome = ErrorClassifier.classify(reply)) {
                    Outcome.Success -> (reply as Reply.Http).body
                    is Outcome.Retry -> return Result.Failed(outcome.kind, outcome.detail)
                    is Outcome.Fatal -> return Result.Failed(outcome.kind, outcome.detail)
                }
                val items = items(body, "repositories") ?: return unreadable()
                for (item in items) toChoice(item)?.let { repos.putIfAbsent(it.fullName.lowercase(java.util.Locale.ROOT), it) }
                if (items.size < OkHttpGitHubTransport.PAGE_SIZE) break
            }
        }
        if (repos.isEmpty()) return Result.NoRepositories
        return Result.Found(repos.values.sortedBy { it.fullName.lowercase(java.util.Locale.ROOT) })
    }

    private fun unreadable() = Result.Failed(FailureKind.SERVER, "unreadable answer")

    @Suppress("UNCHECKED_CAST")
    private fun items(body: String, key: String): List<Map<String, Any?>>? = runCatching {
        ((Json.parse(body) as Map<String, Any?>)[key] as List<Any?>).map { it as Map<String, Any?> }
    }.getOrNull()

    @Suppress("UNCHECKED_CAST")
    private fun toChoice(item: Map<String, Any?>): RepoChoice? {
        val fullName = item["full_name"] as? String ?: return null
        if (RepoSpec.parse(fullName) == null) return null
        if (item["archived"] == true) return null // read-only: nothing can be pushed
        if ((item["permissions"] as? Map<String, Any?>)?.get("push") == false) return null
        val branch = (item["default_branch"] as? String)?.takeIf { RepoSpec.isValidBranch(it) } ?: FALLBACK_BRANCH
        return RepoChoice(fullName, branch, item["private"] == true)
    }
}

/** The public address where the GitHub App is installed or its repositories are changed. */
object GitHubAppLinks {
    fun installUrl(slug: String): String? =
        slug.takeIf { it.isNotBlank() }?.let { "https://github.com/apps/$it/installations/new" }

    /** Only github.com addresses are ever opened from a server answer. */
    fun safeVerificationUri(uri: String): String =
        if (uri.startsWith("https://github.com/")) uri else DeviceFlow.DEFAULT_VERIFICATION_URI
}
