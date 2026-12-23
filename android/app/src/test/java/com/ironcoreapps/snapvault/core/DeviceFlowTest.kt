package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.core.DeviceFlow.Problem
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeviceFlowTest {

    private val deviceCode = "3584d83530557fdd1f46af8289938c8ef79f9dc5"
    private var clock = 1_000L
    private val transport = FakeTransport()
    private val flow = DeviceFlow(transport, "Iv1.testclient", now = { clock })

    private fun json(vararg pairs: Pair<String, Any?>) = Reply.Http(200, Json.stringify(mapOf(*pairs)))

    private val codeReply = json(
        "device_code" to deviceCode,
        "user_code" to "WDJB-MJHT",
        "verification_uri" to "https://github.com/login/device",
        "expires_in" to 900L,
        "interval" to 5L,
    )

    private fun started(): DeviceCode = (flow.start() as DeviceFlow.Start.Ok).code

    // --- start ---

    @Test
    fun startAsksForACodeWithTheClientIdOnly() {
        transport.oauthHandler = { _, _, _ -> codeReply }
        val code = started()
        assertEquals("login/device/code", transport.oauthRequests.single().first)
        assertEquals(mapOf("client_id" to "Iv1.testclient"), transport.oauthRequests.single().second)
        assertEquals("WDJB-MJHT", code.userCode)
        assertEquals(1_900L, code.expiresAt)
        assertEquals(5, code.interval)
        assertEquals("https://github.com/login/device", code.verificationUri)
    }

    @Test
    fun startErrorsAreTold() {
        transport.oauthHandler = { _, _, _ -> json("error" to "device_flow_disabled", "error_description" to "off") }
        assertEquals(Problem.FLOW_DISABLED, (flow.start() as DeviceFlow.Start.Failed).problem)

        transport.oauthHandler = { _, _, _ -> json("error" to "incorrect_client_credentials") }
        assertEquals(Problem.REJECTED, (flow.start() as DeviceFlow.Start.Failed).problem)

        transport.oauthHandler = { _, _, _ -> Reply.NetworkError("timeout") }
        assertEquals(Problem.NETWORK, (flow.start() as DeviceFlow.Start.Failed).problem)

        transport.oauthHandler = { _, _, _ -> Reply.Http(503, "<html>down</html>") }
        assertEquals(Problem.NETWORK, (flow.start() as DeviceFlow.Start.Failed).problem)

        transport.oauthHandler = { _, _, _ -> Reply.Http(200, "not json") }
        assertEquals(Problem.NETWORK, (flow.start() as DeviceFlow.Start.Failed).problem)

        transport.oauthHandler = { _, _, _ -> json("user_code" to "X") } // incomplete answer
        assertEquals(Problem.REJECTED, (flow.start() as DeviceFlow.Start.Failed).problem)
    }

    // --- one poll ---

    private fun pollWith(reply: Reply): DeviceFlow.Poll {
        transport.oauthRequests.clear() // the handler counts requests: number 0 is the code request
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else reply }
        return flow.pollOnce(started())
    }

    @Test
    fun pollSendsTheDeviceGrantWithoutAnySecret() {
        pollWith(json("error" to "authorization_pending"))
        val (path, form) = transport.oauthRequests.last()
        assertEquals("login/oauth/access_token", path)
        assertEquals(
            mapOf(
                "client_id" to "Iv1.testclient",
                "device_code" to deviceCode,
                "grant_type" to "urn:ietf:params:oauth:grant-type:device_code",
            ),
            form,
        )
        assertFalse(form.containsKey("client_secret"))
    }

    @Test
    fun eachErrorCodeIsHandledOnItsOwnEvenWithHttp200() {
        assertEquals(DeviceFlow.Poll.Pending, pollWith(json("error" to "authorization_pending")))
        assertEquals(DeviceFlow.Poll.SlowDown(10), pollWith(json("error" to "slow_down", "interval" to 10L)))
        assertEquals(DeviceFlow.Poll.SlowDown(null), pollWith(json("error" to "slow_down")))
        assertEquals(Problem.EXPIRED, (pollWith(json("error" to "expired_token")) as DeviceFlow.Poll.Failed).problem)
        assertEquals(Problem.DENIED, (pollWith(json("error" to "access_denied")) as DeviceFlow.Poll.Failed).problem)
        assertEquals(Problem.FLOW_DISABLED, (pollWith(json("error" to "device_flow_disabled")) as DeviceFlow.Poll.Failed).problem)
        assertEquals(Problem.REJECTED, (pollWith(json("error" to "incorrect_device_code")) as DeviceFlow.Poll.Failed).problem)
        assertEquals(Problem.REJECTED, (pollWith(json("error" to "unsupported_grant_type")) as DeviceFlow.Poll.Failed).problem)
        assertEquals(Problem.REJECTED, (pollWith(json("error" to "incorrect_client_credentials")) as DeviceFlow.Poll.Failed).problem)
        // The same codes with a 4xx status (GitHub does not always use 200).
        assertEquals(DeviceFlow.Poll.Pending, pollWith(Reply.Http(400, "{\"error\":\"authorization_pending\"}")))
    }

    @Test
    fun networkTroubleAnd5xxAreTransientNotFinal() {
        assertTrue(pollWith(Reply.NetworkError("reset")) is DeviceFlow.Poll.Transient)
        assertTrue(pollWith(Reply.Http(502, "bad gateway")) is DeviceFlow.Poll.Transient)
        assertTrue(pollWith(Reply.Http(200, "<html>")) is DeviceFlow.Poll.Transient)
        assertTrue(pollWith(Reply.Http(404, "<html>")) is DeviceFlow.Poll.Failed)
        // The same codes with a JSON body that is not an OAuth error.
        for (code in listOf(408, 429, 500, 503)) {
            assertTrue(pollWith(Reply.Http(code, "{\"message\":\"try later\"}")) is DeviceFlow.Poll.Transient)
        }
        assertTrue(pollWith(Reply.Http(404, "{\"message\":\"Not Found\"}")) is DeviceFlow.Poll.Failed)
        // An OAuth error counts whatever the status is.
        assertTrue(pollWith(Reply.Http(503, "{\"error\":\"access_denied\"}")) is DeviceFlow.Poll.Failed)
    }

    @Test
    fun aGrantCarriesAccessRefreshAndExpiry() {
        val poll = pollWith(
            json(
                "access_token" to "ghu_abcdefghijklmnopqrstuvwxyz0123456789",
                "expires_in" to 28_800L,
                "refresh_token" to "ghr_abcdefghijklmnopqrstuvwxyz0123456789",
                "refresh_token_expires_in" to 15_811_200L,
                "token_type" to "bearer",
            ),
        ) as DeviceFlow.Poll.Granted
        val c = poll.credentials
        assertEquals(CredentialKind.GITHUB, c.kind)
        assertEquals("ghu_abcdefghijklmnopqrstuvwxyz0123456789", c.access)
        assertEquals("ghr_abcdefghijklmnopqrstuvwxyz0123456789", c.refresh)
        assertEquals(1_000L + 28_800L, c.expiresAt)
        assertFalse(c.needsLogin)
    }

    @Test
    fun aTokenThatDoesNotExpireHasNoExpiryOrRefresh() {
        val c = (pollWith(json("access_token" to "ghu_x1234567890123456", "token_type" to "bearer")) as DeviceFlow.Poll.Granted).credentials
        assertNull(c.expiresAt)
        assertNull(c.refresh)
    }

    // --- the loop ---

    @Test
    fun theLoopWaitsTheIntervalAndGrowsItOnSlowDown() = runBlocking {
        val answers = listOf(
            json("error" to "authorization_pending"),
            json("error" to "slow_down", "interval" to 10L),
            json("error" to "authorization_pending"),
            json("access_token" to "ghu_granted123456789012", "expires_in" to 28_800L, "refresh_token" to "ghr_r123456789012345"),
        )
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else answers[n - 1] }
        val pauses = mutableListOf<Long>()
        val done = flow.await(started()) { seconds -> pauses += seconds; clock += seconds } as DeviceFlow.Final.Granted
        assertEquals(listOf(5L, 5L, 10L, 10L), pauses) // 5 s until slow_down, then the 10 s GitHub asked for
        assertEquals("ghu_granted123456789012", done.credentials.access)
    }

    @Test
    fun slowDownWithoutANumberAddsFiveSeconds() = runBlocking {
        val answers = listOf(json("error" to "slow_down"), json("error" to "slow_down"), json("access_token" to "ghu_a1234567890123456"))
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else answers[n - 1] }
        val pauses = mutableListOf<Long>()
        flow.await(started()) { seconds -> pauses += seconds; clock += seconds }
        assertEquals(listOf(5L, 10L, 15L), pauses)
    }

    @Test
    fun theLoopEndsWhenTheCodeExpiresAndSendsNothingAfterwards() = runBlocking {
        transport.oauthHandler = { n, _, _ -> if (n == 0) json(
            "device_code" to deviceCode, "user_code" to "AAAA-BBBB", "verification_uri" to "https://github.com/login/device",
            "expires_in" to 20L, "interval" to 5L,
        ) else json("error" to "authorization_pending") }
        val result = flow.await(started()) { seconds -> clock += seconds } as DeviceFlow.Final.Failed
        assertEquals(Problem.EXPIRED, result.problem)
        // Polls at +5, +10, +15; at +20 the code is dead and no fourth request goes out. (1 request = the code itself.)
        assertEquals(1 + 3, transport.oauthRequests.size)
    }

    @Test
    fun theServerSayingExpiredEndsTheLoop() = runBlocking {
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else json("error" to "expired_token") }
        val result = flow.await(started()) { clock += it } as DeviceFlow.Final.Failed
        assertEquals(Problem.EXPIRED, result.problem)
    }

    @Test
    fun declinedAndDisabledEndTheLoop() = runBlocking {
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else json("error" to "access_denied") }
        assertEquals(Problem.DENIED, (flow.await(started()) { clock += it } as DeviceFlow.Final.Failed).problem)
        transport.oauthRequests.clear()
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else json("error" to "device_flow_disabled") }
        assertEquals(Problem.FLOW_DISABLED, (flow.await(started()) { clock += it } as DeviceFlow.Final.Failed).problem)
    }

    @Test
    fun networkTroubleDoesNotEndTheLoop() = runBlocking {
        val answers = listOf(Reply.NetworkError("offline"), Reply.Http(503, ""), json("access_token" to "ghu_ok123456789012345"))
        transport.oauthHandler = { n, _, _ -> if (n == 0) codeReply else answers[n - 1] }
        val done = flow.await(started()) { clock += it }
        assertTrue(done is DeviceFlow.Final.Granted)
    }

    // --- secrets ---

    @Test
    fun theDeviceCodeIsNeverInATextOrToString() {
        transport.oauthHandler = { _, _, _ -> codeReply }
        val code = started()
        assertFalse(code.toString().contains(deviceCode))
        // An error text that echoes the device code is scrubbed.
        val poll = pollWith(json("error" to "weird", "error_description" to "bad code $deviceCode given")) as DeviceFlow.Poll.Failed
        assertFalse(poll.detail.contains(deviceCode))
        val startError = run {
            transport.oauthHandler = { _, _, _ -> json("error" to "weird", "device_code" to deviceCode, "error_description" to "x $deviceCode") }
            (flow.start() as DeviceFlow.Start.Failed).detail
        }
        assertFalse(startError.contains(deviceCode))
    }

    // --- the real transport: address, form and headers ---

    private fun realTransport(seen: MutableList<okhttp3.Request>, bodies: MutableList<String>, answer: String = "{}") = OkHttpGitHubTransport(
        OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            seen += request
            request.body?.let { bodies += Buffer().also { b -> it.writeTo(b) }.readUtf8() }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("ok")
                .body(answer.toResponseBody("application/json".toMediaType())).build()
        }.build(),
    )

    @Test
    fun theOAuthPostIsAFormToGithubComWithoutAuthorization() {
        val seen = mutableListOf<okhttp3.Request>()
        val bodies = mutableListOf<String>()
        realTransport(seen, bodies).postOAuth("login/oauth/access_token", mapOf("client_id" to "Iv1.x", "grant_type" to "urn:ietf:params:oauth:grant-type:device_code"))
        val request = seen.single()
        assertEquals("https://github.com/login/oauth/access_token", request.url.toString())
        assertEquals("POST", request.method)
        assertEquals("application/json", request.header("Accept"))
        assertNull(request.header("Authorization"))
        assertTrue(request.body!!.contentType().toString().startsWith("application/x-www-form-urlencoded"))
        assertEquals("client_id=Iv1.x&grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Adevice_code", bodies.single())
    }

    @Test
    fun theInstallationCallsUseTheUserTokenAndPaging() {
        val seen = mutableListOf<okhttp3.Request>()
        val bodies = mutableListOf<String>()
        val real = realTransport(seen, bodies)
        real.getInstallations("ghu_secrettoken1234567", 2)
        real.getInstallationRepositories("ghu_secrettoken1234567", 77L, 1)
        assertEquals("https://api.github.com/user/installations?per_page=100&page=2", seen[0].url.toString())
        assertEquals("https://api.github.com/user/installations/77/repositories?per_page=100&page=1", seen[1].url.toString())
        assertEquals("Bearer ghu_secrettoken1234567", seen[0].header("Authorization"))
    }
}
