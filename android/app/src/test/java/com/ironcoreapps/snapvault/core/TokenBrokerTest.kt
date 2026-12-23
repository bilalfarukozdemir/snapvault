package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** In-memory [CredentialStore] that logs what happens to it, so tests can check the order of events. */
private class MemoryCredentials(
    var value: Credentials? = null,
    private val log: MutableList<String> = mutableListOf(),
) : CredentialStore {
    var failSaves = 0
    var saves = 0

    @Synchronized override fun load(): Credentials? = value

    @Synchronized override fun save(credentials: Credentials): Boolean {
        if (failSaves > 0) { failSaves--; return false }
        saves++
        log += "save"
        value = credentials
        return true
    }

    @Synchronized override fun replaceIf(old: Credentials, new: Credentials): Replaced = when {
        value != old -> Replaced.CHANGED
        save(new) -> Replaced.DONE
        else -> Replaced.NOT_WRITTEN
    }

    @Synchronized override fun clear() { value = null }
}

class TokenBrokerTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private var clock = 10_000L
    private val log = mutableListOf<String>()
    private val transport = FakeTransport()
    private val store = MemoryCredentials(log = log)
    private val broker = TokenBroker(store, transport, "Iv1.testclient", now = { clock })
    private val session = TokenSession(broker)

    private val oldAccess = "ghu_OLDACCESS000000000000000000000000"
    private val oldRefresh = "ghr_OLDREFRESH00000000000000000000000"
    private val newAccess = "ghu_NEWACCESS000000000000000000000000"
    private val newRefresh = "ghr_NEWREFRESH00000000000000000000000"

    private fun github(expiresAt: Long = clock + 28_800, needsLogin: Boolean = false) =
        Credentials(CredentialKind.GITHUB, oldAccess, oldRefresh, expiresAt, needsLogin)

    private fun grant(access: String = newAccess, refresh: String = newRefresh) = Reply.Http(
        200,
        Json.stringify(mapOf("access_token" to access, "expires_in" to 28_800L, "refresh_token" to refresh, "token_type" to "bearer")),
    )

    private fun error(code: String, description: String? = null) =
        Reply.Http(200, Json.stringify(listOfNotNull("error" to code, description?.let { "error_description" to it }).toMap()))

    private fun token(result: TokenBroker.Result) = (result as TokenBroker.Result.Token).value

    // --- who gets renewed ---

    @Test
    fun aPastedTokenIsReturnedAsIsAndNeverRenewed() {
        store.value = Credentials(CredentialKind.MANUAL, "github_pat_manual0123456789")
        clock += 10_000_000
        assertEquals("github_pat_manual0123456789", token(broker.current()))
        assertTrue(transport.oauthRequests.isEmpty())
        assertFalse((broker.current() as TokenBroker.Result.Token).refreshable)
    }

    @Test
    fun aFreshTokenIsUsedWithoutAnyRequest() {
        store.value = github(expiresAt = clock + 28_800)
        assertEquals(oldAccess, token(broker.current()))
        assertTrue(transport.oauthRequests.isEmpty())
    }

    @Test
    fun noCredentialsMeansNoCredentials() {
        assertEquals(TokenBroker.Result.NoCredentials, broker.current())
    }

    @Test
    fun aTokenThatNeverExpiresIsNeverRenewed() {
        store.value = Credentials(CredentialKind.GITHUB, oldAccess, null, null)
        clock += 100_000_000
        assertEquals(oldAccess, token(broker.current()))
        assertTrue(transport.oauthRequests.isEmpty())
    }

    // --- renewing ---

    @Test
    fun aTokenInsideTheSafetyMarginIsRenewedBeforeItDies() {
        transport.oauthHandler = { _, _, _ -> grant() }
        store.value = github(expiresAt = clock + TokenBroker.MARGIN_SECONDS - 1)
        assertEquals(newAccess, token(broker.current()))

        val (path, form) = transport.oauthRequests.single()
        assertEquals("login/oauth/access_token", path)
        assertEquals(
            mapOf("client_id" to "Iv1.testclient", "grant_type" to "refresh_token", "refresh_token" to oldRefresh),
            form,
        )
        assertFalse("a device-flow app has no client secret and must not send one", form.containsKey("client_secret"))
        assertEquals(Credentials(CredentialKind.GITHUB, newAccess, newRefresh, clock + 28_800), store.value)
    }

    @Test
    fun justOutsideTheMarginNothingHappens() {
        store.value = github(expiresAt = clock + TokenBroker.MARGIN_SECONDS + 1)
        assertEquals(oldAccess, token(broker.current()))
        assertTrue(transport.oauthRequests.isEmpty())
    }

    @Test
    fun everyRenewalUsesTheNewestRefreshToken() {
        val answers = listOf(grant("ghu_A1111111111111111111", "ghr_R1111111111111111111"), grant("ghu_A2222222222222222222", "ghr_R2222222222222222222"))
        transport.oauthHandler = { n, _, _ -> answers[n] }
        store.value = github(expiresAt = clock - 1)
        broker.current()
        clock += 28_800
        broker.current()
        assertEquals(oldRefresh, transport.oauthRequests[0].second["refresh_token"])
        assertEquals("ghr_R1111111111111111111", transport.oauthRequests[1].second["refresh_token"])
        assertEquals("ghu_A2222222222222222222", store.value?.access)
    }

    @Test
    fun theNewPairIsSavedBeforeItIsUsed() {
        transport.oauthHandler = { _, _, _ -> log += "post"; grant() }
        store.value = github(expiresAt = clock - 1)
        transport.tokenRule = { token -> log += "use:$token"; null }
        AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(listOf("post", "save", "use:$newAccess"), log)
    }

    @Test
    fun ifTheNewPairCannotBeSavedItIsNotUsed() {
        transport.oauthHandler = { _, _, _ -> grant() }
        store.value = github(expiresAt = clock - 1)
        store.failSaves = 1
        val result = broker.current()
        assertTrue(result is TokenBroker.Result.Transient)
        assertEquals(oldAccess, store.value?.access)

        // Through the session the request is not sent at all; the queue sees a network-style retry.
        store.failSaves = 1
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertTrue(reply is Reply.NetworkError)
        assertTrue(transport.seenTokens.none { it == newAccess })
    }

    // --- one renewal for everybody ---

    @Test
    fun parallelCallersCauseExactlyOneRenewalRequest() {
        transport.oauthHandler = { _, _, _ -> Thread.sleep(150); grant() } // slow enough for all threads to queue up
        store.value = github(expiresAt = clock - 1)

        val threads = 12
        val pool = Executors.newFixedThreadPool(threads)
        val start = CountDownLatch(1)
        val results = java.util.Collections.synchronizedList(mutableListOf<String>())
        val done = CountDownLatch(threads)
        repeat(threads) {
            pool.execute {
                start.await()
                results += token(broker.current())
                done.countDown()
            }
        }
        start.countDown()
        assertTrue(done.await(20, TimeUnit.SECONDS))
        pool.shutdown()

        assertEquals("one request, not $threads", 1, transport.oauthRequests.size)
        assertEquals(1, store.saves)
        assertEquals(List(threads) { newAccess }, results)
    }

    @Test
    fun separateBrokersShareOneLock() {
        // UploadWorker, ProcessingCheck and the connection test each build their own broker.
        transport.oauthHandler = { _, _, _ -> Thread.sleep(150); grant() }
        store.value = github(expiresAt = clock - 1)
        val other = TokenBroker(store, transport, "Iv1.testclient", now = { clock })
        val pool = Executors.newFixedThreadPool(2)
        val done = CountDownLatch(2)
        for (b in listOf(broker, other)) pool.execute { b.current(); done.countDown() }
        assertTrue(done.await(20, TimeUnit.SECONDS))
        pool.shutdown()
        assertEquals(1, transport.oauthRequests.size)
    }

    // --- failures ---

    @Test
    fun networkAnd5xxTroubleKeepsTheLoginAndTheRecord() {
        store.value = github(expiresAt = clock - 1)
        for (reply in listOf(Reply.NetworkError("timeout"), Reply.Http(500, ""), Reply.Http(503, "<html>"), Reply.Http(429, "{}"))) {
            transport.oauthHandler = { _, _, _ -> reply }
            assertTrue(broker.current() is TokenBroker.Result.Transient)
            assertEquals("the record must stay as it was", github(expiresAt = clock - 1), store.value)
        }
    }

    @Test
    fun aDefiniteRefusalIsNotANetworkProblemAndKeepsTheLogin() {
        store.value = github(expiresAt = clock - 1)
        for (reply in listOf(error("incorrect_client_credentials"), Reply.Http(404, "<html>"), Reply.Http(404, "{\"message\":\"Not Found\"}"))) {
            transport.oauthHandler = { _, _, _ -> reply }
            assertTrue(broker.current() is TokenBroker.Result.Refused)
            val outcome = ErrorClassifier.classify(AuthorizedTransport(transport, session).getRepository(TEST_CONFIG))
            assertEquals(FailureKind.SIGNIN_REFUSED, (outcome as Outcome.Fatal).kind)
            assertEquals(github(expiresAt = clock - 1), store.value)
        }
        assertTrue("no repository request was sent", transport.seenTokens.isEmpty())
    }

    @Test
    fun temporaryOAuthErrorsAndRateLimitsAreTransient() {
        store.value = github(expiresAt = clock - 1)
        for (reply in listOf(error("temporarily_unavailable"), Reply.Http(403, "{\"message\":\"rate limit\"}", rateLimited = true))) {
            transport.oauthHandler = { _, _, _ -> reply }
            assertTrue(broker.current() is TokenBroker.Result.Transient)
        }
    }

    @Test
    fun onlyBadRefreshTokenMeansSignInAgain() {
        store.value = github(expiresAt = clock - 1)
        transport.oauthHandler = { _, _, _ -> error("bad_refresh_token", "The refresh token passed is incorrect or expired.") }
        assertEquals(TokenBroker.Result.LoginRequired, broker.current())
        val kept = store.value!!
        assertTrue(kept.needsLogin)
        assertEquals("the record is kept (the UI says: sign in again)", oldAccess, kept.access)

        // Afterwards it is known without asking GitHub again.
        assertEquals(TokenBroker.Result.LoginRequired, broker.current())
        assertEquals(1, transport.oauthRequests.size)
    }

    @Test
    fun aNewLoginReplacesTheDeadOne() {
        store.value = github(needsLogin = true)
        assertEquals(TokenBroker.Result.LoginRequired, broker.current())
        store.save(Credentials(CredentialKind.GITHUB, newAccess, newRefresh, clock + 28_800))
        assertEquals(newAccess, token(broker.current()))
    }

    @Test
    fun aRenewalThatLostARaceWithASignOutIsDropped() {
        store.value = github(expiresAt = clock - 1)
        transport.oauthHandler = { _, _, _ -> store.value = null; grant() } // user signs out while GitHub answers
        val result = broker.current()
        assertEquals(TokenBroker.Result.NoCredentials, result)
        assertNull(store.value)
    }

    @Test
    fun aRenewalThatLostARaceWithANewLoginKeepsTheNewLogin() {
        store.value = github(expiresAt = clock - 1)
        val fresh = Credentials(CredentialKind.GITHUB, "ghu_FRESHLOGIN000000000000", "ghr_FRESHLOGIN000000000000", clock + 28_800)
        transport.oauthHandler = { _, _, _ -> store.value = fresh; grant() }
        assertEquals("ghu_FRESHLOGIN000000000000", token(broker.current()))
        assertEquals(fresh, store.value)
    }

    // --- 401 ---

    @Test
    fun a401IsAnsweredWithOneRenewalAndOneRepeat() {
        store.value = github() // not expired as far as the clock knows (revoked, or the clock is off)
        transport.tokenRule = { token -> if (token == oldAccess) Reply.Http(401, "{\"message\":\"Bad credentials\"}") else null }
        transport.oauthHandler = { _, _, _ -> grant() }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(200, (reply as Reply.Http).code)
        assertEquals(listOf(oldAccess, newAccess), transport.seenTokens)
        assertEquals(1, transport.oauthRequests.size)
    }

    @Test
    fun aSecond401IsReturnedNotRepeatedAgain() {
        store.value = github()
        transport.tokenRule = { Reply.Http(401, "{\"message\":\"Bad credentials\"}") }
        transport.oauthHandler = { _, _, _ -> grant() }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(401, (reply as Reply.Http).code)
        assertEquals(2, transport.seenTokens.size)
        assertEquals(1, transport.oauthRequests.size)
    }

    @Test
    fun aPastedTokenGetsNoRepeatOn401() {
        store.value = Credentials(CredentialKind.MANUAL, "github_pat_manual0123456789")
        transport.tokenRule = { Reply.Http(401, "{\"message\":\"Bad credentials\"}") }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(401, (reply as Reply.Http).code)
        assertEquals(1, transport.seenTokens.size)
        assertTrue(transport.oauthRequests.isEmpty())
    }

    @Test
    fun ifSomeoneElseAlreadyRenewedThe401IsRepeatedWithoutAnotherRenewal() {
        store.value = github()
        // Another caller renews between our request and its 401.
        transport.tokenRule = { token ->
            if (token == oldAccess) {
                store.value = Credentials(CredentialKind.GITHUB, newAccess, newRefresh, clock + 28_800)
                Reply.Http(401, "{}")
            } else null
        }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(200, (reply as Reply.Http).code)
        assertTrue(transport.oauthRequests.isEmpty())
        assertEquals(listOf(oldAccess, newAccess), transport.seenTokens)
    }

    @Test
    fun aDeadRefreshTokenOn401BecomesABadTokenForTheQueue() {
        store.value = github()
        transport.tokenRule = { Reply.Http(401, "{}") }
        transport.oauthHandler = { _, _, _ -> error("bad_refresh_token") }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(FailureKind.BAD_TOKEN, (ErrorClassifier.classify(reply) as Outcome.Fatal).kind)
        assertTrue(store.value!!.needsLogin)
        // Later requests do not even leave the phone.
        val before = transport.seenTokens.size
        AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        assertEquals(before, transport.seenTokens.size)
    }

    @Test
    fun aTransientRenewalFailureIsARetryNotALogout() {
        store.value = github(expiresAt = clock - 1)
        transport.oauthHandler = { _, _, _ -> Reply.NetworkError("offline") }
        val reply = AuthorizedTransport(transport, session).getRepository(TEST_CONFIG)
        val outcome = ErrorClassifier.classify(reply)
        assertEquals(FailureKind.NETWORK, (outcome as Outcome.Retry).kind)
        assertEquals(github(expiresAt = clock - 1), store.value)
        assertTrue(transport.seenTokens.isEmpty())
    }

    // --- a long upload that outlives the token ---

    @Test
    fun anUploadKeepsGoingAcrossATokenExpiry() {
        store.value = github(expiresAt = clock + 600)
        transport.oauthHandler = { _, _, _ -> grant() }
        val record = preparedRecord(tmp.newFolder(), mapOf("a.jpg" to ByteArray(10) { 1 }, "b.jpg" to ByteArray(10) { 2 }))
        transport.putHandler = { number, _ ->
            if (number == 0) clock += 5_000 // the first file took a long time: the token is gone now
            Reply.Http(201, "{}")
        }
        val uploader = CaptureUploader(AuthorizedTransport(transport, session), TEST_CONFIG, TEST_CLIENT)
        var saved = record
        val result = uploader.upload(record) { saved = it }

        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals(1, transport.oauthRequests.size)
        val tokens = transport.seenTokens
        val firstNew = tokens.indexOf(newAccess)
        assertTrue("the new token was used", firstNew > 0)
        assertTrue(tokens.take(firstNew).all { it == oldAccess })
        assertTrue(tokens.drop(firstNew).all { it == newAccess })
        assertTrue(saved.readyUploaded)
        assertEquals("READY comes last, as always", "READY", transport.committed.last().substringAfterLast('/'))
    }

    // --- secrets stay out of text ---

    @Test
    fun noTokenAppearsInToStringOrInErrorTexts() {
        val c = github()
        for (text in listOf(c.toString(), TokenBroker.Result.Token(oldAccess, true).toString(), TEST_CONFIG.toString())) {
            assertFalse(text, text.contains(oldAccess) || text.contains(oldRefresh) || text.contains("TESTTOKEN"))
        }

        // An error text from GitHub that echoes the tokens is scrubbed on the way out.
        store.value = github(expiresAt = clock - 1)
        transport.oauthHandler = { _, _, _ -> error("weird", "token $oldAccess refresh $oldRefresh") }
        val detail = (broker.current() as TokenBroker.Result.Refused).detail
        assertFalse(detail, detail.contains(oldAccess) || detail.contains(oldRefresh))
        assertFalse(Redact.scrub("x $newAccess y $newRefresh z").contains("NEW"))
    }
}

class RepoPickerTest {

    private val transport = FakeTransport()
    private val session = TokenSession(
        TokenBroker(
            MemoryCredentials(Credentials(CredentialKind.MANUAL, "github_pat_x0123456789012345")),
            transport,
            "Iv1.testclient",
        ),
    )

    private fun installations(vararg ids: Long) =
        Reply.Http(200, Json.stringify(mapOf("total_count" to ids.size, "installations" to ids.map { mapOf("id" to it) })))

    private fun repos(vararg items: Map<String, Any?>) =
        Reply.Http(200, Json.stringify(mapOf("total_count" to items.size, "repositories" to items.toList())))

    private fun repo(name: String, branch: String? = "main", extra: Map<String, Any?> = emptyMap()) =
        linkedMapOf<String, Any?>("full_name" to name, "default_branch" to branch, "private" to true) + extra

    @Test
    fun noInstallationSendsTheUserToTheInstallPage() {
        transport.installationsHandler = { installations() }
        assertEquals(RepoPicker.Result.NoInstallation, RepoPicker.load(session, transport))
    }

    @Test
    fun anInstallationWithoutRepositoriesIsToldApart() {
        transport.installationsHandler = { installations(5) }
        assertEquals(RepoPicker.Result.NoRepositories, RepoPicker.load(session, transport))
    }

    @Test
    fun repositoriesComeSortedWithTheirDefaultBranchAndWithoutDeadEnds() {
        transport.installationsHandler = { installations(1, 2) }
        transport.installationReposHandler = { id, _ ->
            if (id == 1L) {
                repos(
                    repo("octo/zeta", "trunk"),
                    repo("octo/archived", extra = mapOf("archived" to true)),
                    repo("octo/readonly", extra = mapOf("permissions" to mapOf("push" to false))),
                    repo("octo/Alpha", branch = null),
                    repo("bad name/x"),
                )
            } else {
                repos(repo("octo/zeta", "other"), repo("org/vault", "develop", mapOf("permissions" to mapOf("push" to true))))
            }
        }
        val found = (RepoPicker.load(session, transport) as RepoPicker.Result.Found).repos
        assertEquals(listOf("octo/Alpha", "octo/zeta", "org/vault"), found.map { it.fullName })
        assertEquals(listOf("main", "trunk", "develop"), found.map { it.defaultBranch })
    }

    @Test
    fun pagesAreFollowedUntilOneIsShort() {
        val pages = mutableListOf<Int>()
        transport.installationsHandler = { installations(1) }
        transport.installationReposHandler = { _, page ->
            pages += page
            if (page == 1) repos(*Array(100) { repo("octo/r$it") }) else repos(repo("octo/last"))
        }
        val found = (RepoPicker.load(session, transport) as RepoPicker.Result.Found).repos
        assertEquals(listOf(1, 2), pages)
        assertEquals(101, found.size)
    }

    @Test
    fun failuresKeepTheirKind() {
        transport.installationsHandler = { Reply.Http(401, "{\"message\":\"Bad credentials\"}") }
        assertEquals(FailureKind.BAD_TOKEN, (RepoPicker.load(session, transport) as RepoPicker.Result.Failed).kind)
        transport.installationsHandler = { Reply.Http(502, "") }
        assertEquals(FailureKind.SERVER, (RepoPicker.load(session, transport) as RepoPicker.Result.Failed).kind)
        transport.installationsHandler = { Reply.NetworkError("offline") }
        assertEquals(FailureKind.NETWORK, (RepoPicker.load(session, transport) as RepoPicker.Result.Failed).kind)
        transport.installationsHandler = { Reply.Http(200, "[]") }
        assertNotNull((RepoPicker.load(session, transport) as RepoPicker.Result.Failed).detail)
    }

    @Test
    fun accessToTheSavedRepositoryIsReadFromTheList() {
        val list = listOf(RepoChoice("Octo/Vault", "main", true))
        assertEquals(RepoAccess.GRANTED, RepoAccess.of("octo/vault", list))
        assertEquals(RepoAccess.MISSING, RepoAccess.of("octo/other", list))
        assertEquals("the app is not installed", RepoAccess.MISSING, RepoAccess.of("octo/vault", emptyList()))
        assertEquals("loading or failed", RepoAccess.UNKNOWN, RepoAccess.of("octo/vault", null))
        assertEquals("nothing saved yet", RepoAccess.UNKNOWN, RepoAccess.of("", list))
    }

    @Test
    fun onlyGithubComAddressesAreOpened() {
        assertEquals("https://github.com/login/device", GitHubAppLinks.safeVerificationUri("https://evil.example/login/device"))
        assertEquals("https://github.com/login/device", GitHubAppLinks.safeVerificationUri("http://github.com/login/device"))
        assertEquals("https://github.com/login/device", GitHubAppLinks.safeVerificationUri("https://github.com/login/device"))
        assertEquals("https://github.com/apps/my-app/installations/new", GitHubAppLinks.installUrl("my-app"))
        assertNull(GitHubAppLinks.installUrl(""))
    }
}
