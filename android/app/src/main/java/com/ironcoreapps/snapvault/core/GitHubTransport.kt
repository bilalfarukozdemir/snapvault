package com.ironcoreapps.snapvault.core

import java.io.File

/** Content of one file to create through the Contents API. */
sealed interface Payload {
    class Bytes(val bytes: ByteArray) : Payload
    class LocalFile(val file: File) : Payload
}

/** Outcome of one HTTP exchange with GitHub, before any interpretation. */
sealed interface Reply {
    /** [rateLimited] is true when the response says the rate limit is exhausted or asks to wait. */
    data class Http(val code: Int, val body: String = "", val rateLimited: Boolean = false) : Reply

    /** DNS failure, timeout, connection reset, … — nothing reached the server or no answer came back. */
    data class NetworkError(val message: String) : Reply

    /** The request was not sent: GitHub definitively refuses to renew the sign-in (not an expired login). */
    data class SignInRefused(val detail: String) : Reply
}

/**
 * The only door to GitHub. The OkHttp implementation lives in [OkHttpGitHubTransport]; tests use
 * a fake, which is why no HTTP mocking library is needed.
 *
 * Paths are repository-relative (`inbox/<dir>/capture.json`).
 */
interface GitHubTransport {
    /** `PUT /repos/{owner}/{repo}/contents/{path}` creating a new file on [RepoConfig.branch]. */
    fun putFile(config: RepoConfig, path: String, payload: Payload, message: String): Reply

    /** `GET /repos/{owner}/{repo}/contents/{path}?ref={branch}`: 200 if it exists, 404 if not. */
    fun getContents(config: RepoConfig, path: String): Reply

    /** `GET /repos/{owner}/{repo}`: access check; the body carries the `permissions` object. */
    fun getRepository(config: RepoConfig): Reply

    /** `GET /repos/{owner}/{repo}/branches/{branch}`: 404 if the branch does not exist. */
    fun getBranch(config: RepoConfig): Reply

    /** The latest public snapvault release. Sent without the user's token or any other user data. */
    fun getLatestRelease(): Reply

    /**
     * `POST https://github.com/<path>` with a form body and `Accept: application/json`: the device flow
     * (`login/device/code`) and the token endpoint (`login/oauth/access_token`). GitHub reports many
     * errors with HTTP 200 and an `error` field, so the body must be read whatever the status.
     * The form carries secrets (device code, refresh token) and is never logged.
     */
    fun postOAuth(path: String, form: Map<String, String>): Reply

    /** `GET /user/installations?per_page=100&page=N` with a user access token. */
    fun getInstallations(token: String, page: Int): Reply

    /** `GET /user/installations/{id}/repositories?per_page=100&page=N` with a user access token. */
    fun getInstallationRepositories(token: String, installationId: Long, page: Int): Reply
}
