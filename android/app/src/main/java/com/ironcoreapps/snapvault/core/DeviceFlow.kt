package com.ironcoreapps.snapvault.core

/** What GitHub says about a device-flow code. [deviceCode] is a secret; [userCode] is shown to the user. */
data class DeviceCode(
    val deviceCode: String,
    val userCode: String,
    val verificationUri: String,
    /** Epoch seconds after which the code is dead. */
    val expiresAt: Long,
    /** Seconds to wait between polls. */
    val interval: Int,
) {
    override fun toString(): String =
        "DeviceCode(deviceCode=<redacted>, userCode=$userCode, verificationUri=$verificationUri, expiresAt=$expiresAt, interval=$interval)"
}

/** Replies of the two OAuth endpoints, read the same way for the device flow and for refreshing. */
internal object OAuthReply {

    sealed interface Parsed {
        /** A JSON object with an OAuth `error` (whatever the HTTP status: GitHub uses 200 too) or a 2xx one. */
        class Fields(val map: Map<String, Any?>) : Parsed

        /** Nothing usable: network failure, 5xx, rate limit, or a 2xx that is not JSON. Worth trying again. */
        class Transient(val detail: String) : Parsed

        /** A 4xx without an OAuth `error`. */
        class Rejected(val detail: String) : Parsed
    }

    fun parse(reply: Reply): Parsed = when (reply) {
        is Reply.NetworkError -> Parsed.Transient(Redact.scrub(reply.message).take(MAX_DETAIL))
        is Reply.SignInRefused -> Parsed.Rejected(Redact.scrub(reply.detail).take(MAX_DETAIL))
        is Reply.Http -> {
            @Suppress("UNCHECKED_CAST")
            val map = runCatching { Json.parse(reply.body) as? Map<String, Any?> }.getOrNull()
            when {
                map != null && error(map) != null -> Parsed.Fields(map)
                reply.code in 500..599 || reply.code == 408 || reply.code == 429 || reply.rateLimited ->
                    Parsed.Transient("HTTP ${reply.code}")
                reply.code in 200..299 -> if (map != null) Parsed.Fields(map) else Parsed.Transient("unreadable answer")
                else -> Parsed.Rejected("HTTP ${reply.code}")
            }
        }
    }

    fun error(fields: Map<String, Any?>): String? = (fields["error"] as? String)?.takeIf { it.isNotEmpty() }

    /** The text GitHub gives for an error, scrubbed of [secrets] and shortened. */
    fun describe(fields: Map<String, Any?>, vararg secrets: String?): String {
        val code = error(fields)?.filter { it.isLetterOrDigit() || it == '_' }?.take(MAX_CODE).orEmpty()
        val text = (fields["error_description"] as? String).orEmpty()
        return Redact.scrub(if (text.isEmpty()) code else "$code: $text", *secrets).take(MAX_DETAIL)
    }

    /** Access token (+ refresh token and expiry when present) of a successful token answer. */
    fun credentials(fields: Map<String, Any?>, now: Long, keepRefresh: String? = null): Credentials? {
        val access = (fields["access_token"] as? String)?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val refresh = (fields["refresh_token"] as? String)?.trim()?.takeIf { it.isNotEmpty() } ?: keepRefresh
        val lifetime = (fields["expires_in"] as? Number)?.toLong()?.takeIf { it > 0 }
        return Credentials(CredentialKind.GITHUB, access, refresh, lifetime?.let { now + it })
    }

    private const val MAX_DETAIL = 160
    private const val MAX_CODE = 60
}

/**
 * GitHub's device flow, split into steps so that each reply can be tested on its own: [start] asks for a
 * code, [pollOnce] asks whether the user has approved it, and [await] runs the polling loop with the
 * wait handed in (so tests never sleep and the UI can cancel).
 *
 * No client secret is involved anywhere. The device code is a secret: it is kept out of every message
 * and `toString`.
 */
class DeviceFlow(
    private val transport: GitHubTransport,
    private val clientId: String,
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
) {

    enum class Problem {
        /** Could not reach GitHub (only [start] ends with it; polling keeps trying until the code expires). */
        NETWORK,

        /** "Enable Device Flow" is off for the GitHub App. */
        FLOW_DISABLED,

        /** The code expired before it was approved. */
        EXPIRED,

        /** The user declined on GitHub. */
        DENIED,

        /** Anything else GitHub refuses (wrong client id, malformed request, …). */
        REJECTED,

        /** GitHub approved, but the login could not be written on this phone. */
        NOT_STORED,
    }

    sealed interface Start {
        data class Ok(val code: DeviceCode) : Start
        data class Failed(val problem: Problem, val detail: String) : Start
    }

    sealed interface Poll {
        object Pending : Poll
        data class SlowDown(val interval: Int?) : Poll
        class Granted(val credentials: Credentials) : Poll
        data class Failed(val problem: Problem, val detail: String) : Poll
        data class Transient(val detail: String) : Poll
    }

    sealed interface Final {
        class Granted(val credentials: Credentials) : Final
        data class Failed(val problem: Problem, val detail: String) : Final
    }

    fun start(): Start {
        val reply = transport.postOAuth(DEVICE_CODE_PATH, mapOf("client_id" to clientId))
        return when (val parsed = OAuthReply.parse(reply)) {
            is OAuthReply.Parsed.Transient -> Start.Failed(Problem.NETWORK, parsed.detail)
            is OAuthReply.Parsed.Rejected -> Start.Failed(Problem.REJECTED, parsed.detail)
            is OAuthReply.Parsed.Fields -> {
                val fields = parsed.map
                val error = OAuthReply.error(fields)
                val deviceCode = (fields["device_code"] as? String).orEmpty()
                val userCode = (fields["user_code"] as? String).orEmpty()
                val uri = (fields["verification_uri"] as? String).orEmpty()
                val lifetime = (fields["expires_in"] as? Number)?.toLong() ?: 0
                val interval = (fields["interval"] as? Number)?.toInt() ?: DEFAULT_INTERVAL
                when {
                    error == "device_flow_disabled" -> Start.Failed(Problem.FLOW_DISABLED, OAuthReply.describe(fields, deviceCode))
                    error != null -> Start.Failed(Problem.REJECTED, OAuthReply.describe(fields, deviceCode))
                    deviceCode.isEmpty() || userCode.isEmpty() || lifetime <= 0 ->
                        Start.Failed(Problem.REJECTED, "unexpected answer")
                    else -> Start.Ok(
                        DeviceCode(deviceCode, userCode, uri.ifEmpty { DEFAULT_VERIFICATION_URI }, now() + lifetime, interval.coerceAtLeast(1)),
                    )
                }
            }
        }
    }

    fun pollOnce(code: DeviceCode): Poll {
        val reply = transport.postOAuth(
            TOKEN_PATH,
            mapOf("client_id" to clientId, "device_code" to code.deviceCode, "grant_type" to DEVICE_GRANT),
        )
        return when (val parsed = OAuthReply.parse(reply)) {
            is OAuthReply.Parsed.Transient -> Poll.Transient(parsed.detail)
            is OAuthReply.Parsed.Rejected -> Poll.Failed(Problem.REJECTED, parsed.detail)
            is OAuthReply.Parsed.Fields -> {
                val fields = parsed.map
                when (val error = OAuthReply.error(fields)) {
                    null -> OAuthReply.credentials(fields, now())?.let { Poll.Granted(it) }
                        ?: Poll.Failed(Problem.REJECTED, "unexpected answer")
                    "authorization_pending" -> Poll.Pending
                    "slow_down" -> Poll.SlowDown((fields["interval"] as? Number)?.toInt())
                    "expired_token" -> Poll.Failed(Problem.EXPIRED, error)
                    "access_denied" -> Poll.Failed(Problem.DENIED, error)
                    "device_flow_disabled" -> Poll.Failed(Problem.FLOW_DISABLED, error)
                    else -> Poll.Failed(Problem.REJECTED, OAuthReply.describe(fields, code.deviceCode))
                }
            }
        }
    }

    /**
     * Polls until the user approves, declines, or the code expires. [pause] receives the seconds to
     * wait (the UI uses `delay`, so cancelling the coroutine ends the loop). Network trouble and 5xx do
     * not end the flow; the code's own expiry does. After `slow_down` the interval grows to what GitHub
     * says (or by 5 seconds when it says nothing), and no request is sent once the code has expired.
     */
    suspend fun await(code: DeviceCode, pause: suspend (Long) -> Unit): Final {
        var interval = code.interval.coerceAtLeast(1)
        while (true) {
            if (now() >= code.expiresAt) return Final.Failed(Problem.EXPIRED, "expired_token")
            pause(interval.toLong())
            if (now() >= code.expiresAt) return Final.Failed(Problem.EXPIRED, "expired_token")
            when (val poll = pollOnce(code)) {
                Poll.Pending -> Unit
                is Poll.Transient -> Unit
                // GitHub's own number wins when it is larger; without one (or a smaller one) add the 5 s step.
                is Poll.SlowDown -> interval = poll.interval?.takeIf { it > interval } ?: (interval + SLOW_DOWN_STEP)
                is Poll.Granted -> return Final.Granted(poll.credentials)
                is Poll.Failed -> return Final.Failed(poll.problem, poll.detail)
            }
        }
    }

    companion object {
        const val DEVICE_CODE_PATH = "login/device/code"
        const val TOKEN_PATH = "login/oauth/access_token"
        const val DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
        const val DEFAULT_VERIFICATION_URI = "https://github.com/login/device"
        private const val DEFAULT_INTERVAL = 5
        private const val SLOW_DOWN_STEP = 5
    }
}
