package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ErrorClassifierTest {

    private fun http(code: Int, body: String = "", rateLimited: Boolean = false) =
        ErrorClassifier.classify(Reply.Http(code, body, rateLimited))

    private fun assertRetry(kind: FailureKind, outcome: Outcome) {
        assertTrue("expected Retry($kind) but was $outcome", outcome is Outcome.Retry)
        assertEquals(kind, (outcome as Outcome.Retry).kind)
    }

    private fun assertFatal(kind: FailureKind, outcome: Outcome) {
        assertTrue("expected Fatal($kind) but was $outcome", outcome is Outcome.Fatal)
        assertEquals(kind, (outcome as Outcome.Fatal).kind)
    }

    @Test
    fun successCodes() {
        assertEquals(Outcome.Success, http(200))
        assertEquals(Outcome.Success, http(201))
        assertEquals(Outcome.Success, http(204))
    }

    @Test
    fun unauthorizedIsABadToken() = assertFatal(FailureKind.BAD_TOKEN, http(401, "{\"message\":\"Bad credentials\"}"))

    @Test
    fun forbiddenIsPermanentButAnExhaustedRateLimitIsNot() {
        assertFatal(FailureKind.FORBIDDEN, http(403, "{\"message\":\"Resource not accessible by personal access token\"}"))
        assertRetry(FailureKind.RATE_LIMITED, http(403, "{\"message\":\"API rate limit exceeded\"}", rateLimited = true))
    }

    @Test
    fun notFoundIsPermanent() = assertFatal(FailureKind.NOT_FOUND, http(404, "{\"message\":\"Not Found\"}"))

    @Test
    fun conflictAndUnprocessableAreRetried() {
        assertRetry(FailureKind.CONFLICT, http(409))
        assertRetry(FailureKind.CONFLICT, http(422))
    }

    @Test
    fun serverErrorsAreRetried() {
        for (code in listOf(500, 502, 503, 504)) assertRetry(FailureKind.SERVER, http(code))
    }

    @Test
    fun tooManyRequestsAndTimeoutsAreRetried() {
        assertRetry(FailureKind.RATE_LIMITED, http(429))
        assertRetry(FailureKind.NETWORK, http(408))
    }

    @Test
    fun networkFailuresAreRetried() = assertRetry(FailureKind.NETWORK, ErrorClassifier.classify(Reply.NetworkError("timeout")))

    @Test
    fun oversizedAndOtherClientErrorsArePermanent() {
        assertFatal(FailureKind.TOO_LARGE, http(413))
        assertFatal(FailureKind.REJECTED, http(400))
        assertFatal(FailureKind.REJECTED, http(410))
    }

    @Test
    fun theGitHubMessageIsCarriedAsDetail() {
        val outcome = http(401, "{\"message\":\"Bad credentials\"}") as Outcome.Fatal
        assertEquals("Bad credentials", outcome.detail)
    }

    @Test
    fun aMalformedErrorBodyDoesNotBreakClassification() {
        val outcome = http(401, "<html>not json</html>") as Outcome.Fatal
        assertEquals("HTTP 401", outcome.detail)
    }

    @Test
    fun onlySettingsFailuresAreConfigLevel() {
        val config = FailureKind.values().filter { it.configLevel }
        assertEquals(
            setOf(FailureKind.BAD_TOKEN, FailureKind.FORBIDDEN, FailureKind.NOT_FOUND, FailureKind.SIGNIN_REFUSED),
            config.toSet(),
        )
    }
}
