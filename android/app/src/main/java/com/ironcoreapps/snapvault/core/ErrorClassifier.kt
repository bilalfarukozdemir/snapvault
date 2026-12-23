package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind

/** What to do after a request. */
sealed interface Outcome {
    object Success : Outcome

    /** Transient: keep the capture queued and let WorkManager back off exponentially. */
    data class Retry(val kind: FailureKind, val detail: String) : Outcome

    /** Retrying the same request cannot help; the user has to act. */
    data class Fatal(val kind: FailureKind, val detail: String) : Outcome
}

/**
 * Maps a GitHub reply to an [Outcome]:
 *
 * - 2xx → success
 * - 401 → bad/expired token (fatal)
 * - 403 → exhausted rate limit is transient; otherwise missing permission (fatal)
 * - 404 → repository or branch not found, or the token cannot see the repository (fatal)
 * - 409, 422 → conflict, e.g. a concurrent commit on the branch (transient)
 * - 429, 5xx, 408, network errors → transient
 * - 413 and any other 4xx → rejected (fatal)
 */
object ErrorClassifier {

    fun classify(reply: Reply): Outcome = when (reply) {
        is Reply.NetworkError -> Outcome.Retry(FailureKind.NETWORK, Redact.scrub(reply.message).take(MAX_MESSAGE))
        is Reply.SignInRefused -> Outcome.Fatal(FailureKind.SIGNIN_REFUSED, Redact.scrub(reply.detail).take(MAX_MESSAGE))
        is Reply.Http -> classify(reply)
    }

    private fun classify(reply: Reply.Http): Outcome {
        val detail = messageOf(reply.body).ifEmpty { "HTTP ${reply.code}" }
        return when (reply.code) {
            in 200..299 -> Outcome.Success
            401 -> Outcome.Fatal(FailureKind.BAD_TOKEN, detail)
            403 -> if (reply.rateLimited) {
                Outcome.Retry(FailureKind.RATE_LIMITED, detail)
            } else {
                Outcome.Fatal(FailureKind.FORBIDDEN, detail)
            }
            404 -> Outcome.Fatal(FailureKind.NOT_FOUND, detail)
            409, 422 -> Outcome.Retry(FailureKind.CONFLICT, "HTTP ${reply.code}: $detail")
            408 -> Outcome.Retry(FailureKind.NETWORK, detail)
            429 -> Outcome.Retry(FailureKind.RATE_LIMITED, detail)
            413 -> Outcome.Fatal(FailureKind.TOO_LARGE, detail)
            in 500..599 -> Outcome.Retry(FailureKind.SERVER, "HTTP ${reply.code}")
            else -> Outcome.Fatal(FailureKind.REJECTED, "HTTP ${reply.code}: $detail")
        }
    }

    /** The `message` field of a GitHub error body, shortened; empty if there is none. */
    fun messageOf(body: String): String = runCatching {
        @Suppress("UNCHECKED_CAST")
        Redact.scrub(((Json.parse(body) as? Map<String, Any?>)?.get("message") as? String).orEmpty()).take(MAX_MESSAGE)
    }.getOrDefault("")

    private const val MAX_MESSAGE = 160
}
