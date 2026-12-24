package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.FakeTransport
import com.ironcoreapps.snapvault.core.Json
import com.ironcoreapps.snapvault.core.ProcessingCheck
import com.ironcoreapps.snapvault.core.Reply
import com.ironcoreapps.snapvault.core.TEST_CONFIG
import java.io.File
import java.util.Base64
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class QueueStoreTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val root get() = File(tmp.root, "queue")
    private val store by lazy { QueueStore(root) }

    private fun capture(
        hex: String = "a1b2c3d4",
        now: Long = 1_767_270_600L,
        names: List<String> = emptyList(),
    ): QueueRecord {
        val incoming = File(tmp.root, "incoming").apply { mkdirs() }
        val drafts = names.map { n ->
            val f = File(incoming, "$hex-$n").apply { writeText("data-$n") }
            FileDraft(f.absolutePath, n, "application/octet-stream", f.length())
        }
        return QueueRecord.newCapture("note", null, "", null, drafts, now, hex)
    }

    // ---- atomic add -------------------------------------------------------------------------

    @Test
    fun addMovesFilesAndWritesTheRecordAsOneUnit() {
        val record = capture(names = listOf("a.bin", "b.bin"))
        val originals = record.files.map { File(it.path) }
        val stored = store.add(record)

        assertTrue(stored.files.all { File(it.path).isFile && File(it.path).parentFile.name == record.key })
        assertTrue(originals.none { it.exists() })
        assertEquals(stored, store.get(record.key))
        assertEquals(listOf(record.key), root.list()!!.toList())
    }

    @Test
    fun aFailedAddLeavesNoRecordAndKeepsTheOriginals() {
        val record = capture(names = listOf("a.bin", "b.bin"))
        File(record.files[1].path).delete() // second file vanished: the move cannot complete
        val keptFirst = File(record.files[0].path)
        val content = keptFirst.readText()

        try {
            store.add(record)
            org.junit.Assert.fail("add should have failed")
        } catch (_: Exception) {
        }
        assertNull(store.get(record.key))
        assertTrue(store.list().isEmpty())
        assertTrue("no staging folder is left", root.listFiles().orEmpty().isEmpty())
        assertTrue("the original is restored", keptFirst.isFile)
        assertEquals(content, keptFirst.readText())
    }

    @Test
    fun orphanedStagingFilesAreQueuedNotDeleted() {
        File(root, "20260101T000000Z-deadbeef.adding").apply { mkdirs() }
        File(root, "20260101T000000Z-deadbeef.adding/x").writeText("payload")
        File(root, "20260101T000000Z-cafebabe.adding").apply { mkdirs() } // empty: just removed
        assertTrue(store.list().isEmpty())
        assertEquals(2, store.sweepStaging())
        val queued = store.list().single()
        assertEquals("payload", File(queued.files.single().path).readText())
        assertEquals(listOf(queued.key), root.list()!!.toList())
    }

    private class Death : Error()

    @Test
    fun anAddInterruptedByProcessDeathIsCompletedBySweep() {
        for (diedAfter in 1..2) {
            val record = capture(hex = "0000000$diedAfter", names = listOf("a.bin", "b.bin"))
            val dying = QueueStore(root)
            var staged = 0
            dying.onFileStaged = { if (++staged == diedAfter) throw Death() }
            try {
                dying.add(record)
                org.junit.Assert.fail("should have died")
            } catch (_: Death) {
            }
            assertNull(store.get(record.key))

            assertEquals(1, store.sweepStaging())
            val recovered = store.get(record.key)!!
            assertEquals("note", recovered.text)
            assertEquals(listOf("data-a.bin", "data-b.bin"), recovered.files.map { File(it.path).readText() })
            assertTrue(record.files.none { File(it.path).exists() })
            assertEquals(3, File(root, record.key).list()!!.size)
        }
    }

    @Test
    fun recordFileIsReplacedAtomicallyWithoutTempLeftovers() {
        val stored = store.add(capture())
        store.update(stored.copy(attempts = 3))
        assertEquals(3, store.get(stored.key)!!.attempts)
        assertEquals(listOf("record.json"), File(root, stored.key).list()!!.toList())
    }

    // ---- shared lock ------------------------------------------------------------------------

    @Test
    fun separateInstancesShareOneLock() {
        val a = QueueStore(root)
        val b = QueueStore(root)
        val stored = a.add(capture())
        val pool = Executors.newFixedThreadPool(8)
        val start = CountDownLatch(1)
        repeat(8) { i ->
            pool.execute {
                start.await()
                repeat(25) { n ->
                    val s = if (i % 2 == 0) a else b
                    s.modifyAttempts(stored.key)
                    if (n % 5 == 0) s.list()
                }
            }
        }
        start.countDown()
        pool.shutdown()
        assertTrue(pool.awaitTermination(30, java.util.concurrent.TimeUnit.SECONDS))
        // markSending is a read-modify-write: no lost update across instances.
        assertEquals(8 * 25, a.get(stored.key)!!.attempts)
    }

    private fun QueueStore.modifyAttempts(key: String) {
        markSending(key)
    }

    // ---- compaction ordering ----------------------------------------------------------------

    @Test
    fun theOriginalIsDeletedOnlyAfterTheRecordPointsAtTheCopy() {
        val stored = store.add(capture(names = listOf("big.bin")))
        val original = File(stored.files[0].path)
        val small = File(original.parentFile, "big.small.bin").apply { writeText("s") }
        val updated = stored.copy(files = listOf(stored.files[0].copy(path = small.absolutePath, prepared = true)))

        assertTrue(store.commitPrepared(updated, original))

        assertFalse(original.exists())
        assertEquals(small.absolutePath, store.get(stored.key)!!.files[0].path)
    }

    @Test
    fun theOriginalSurvivesWhenTheRecordCannotBeSaved() {
        val stored = store.add(capture(names = listOf("big.bin")))
        store.delete(stored.key) // user deleted the capture meanwhile; the folder is gone
        val stray = File(tmp.root, "stray.bin").apply { writeText("keep") }

        assertFalse(store.commitPrepared(stored, stray))
        assertTrue("original is kept", stray.exists())
    }

    // ---- error text -------------------------------------------------------------------------

    @Test
    fun storedErrorDetailsNeverHoldATokenOrAHeader() {
        val stored = store.add(capture())
        val token = "ghp_" + "Q1w2E3r4T5y6U7i8O9p0A1s2"
        val marked = store.markError(stored.key, FailureKind.REJECTED, "HTTP 400: Authorization: Bearer $token $token")!!
        assertFalse(marked.errorDetail!!.contains(token))
        assertFalse(store.get(stored.key)!!.errorDetail!!.contains(token))
        val waiting = store.markWaiting(stored.key, FailureKind.NETWORK, "reset by peer $token")!!
        assertFalse(waiting.errorDetail!!.contains(token))
    }

    @Test
    fun targetManifestAndCheckTimeSurviveTheDiskFormat() {
        val stored = store.add(capture()).copy(
            target = "o/r@main",
            targetIds = mapOf("o/s@main" to "0badf00d"),
            manifestB64 = "e30=",
            lastCheckedAt = 42,
        )
        store.update(stored)
        val back = store.get(stored.key)!!
        assertEquals(mapOf("o/s@main" to "0badf00d"), back.targetIds)
        assertEquals("o/r@main", back.target)
        assertEquals("e30=", back.manifestB64)
        assertEquals(42L, back.lastCheckedAt)
    }

    // ---- processing check rotation ----------------------------------------------------------

    @Test
    fun theProcessingCheckVisitsEveryCaptureInRotation() {
        val now = 1_767_270_600L
        val keys = (1..13).map { i ->
            val r = store.add(capture(hex = "%08x".format(i), now = now - i * 60))
            store.markSent(r.key)!!.key
        }
        val transport = FakeTransport()
        val seen = linkedSetOf<String>()

        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        seen += transport.gets
        assertEquals("ten captures, one receipt and one error request each", 20, transport.gets.size)

        transport.gets.clear()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now + 60)
        seen += transport.gets

        assertEquals("every capture was looked at within two runs", keys.size * 2, seen.size)
        // an old capture is not starved: it was checked before any repeat
        assertTrue(transport.gets.any { it.contains("-0000000d/") })
    }

    @Test
    fun aFlaggedCaptureIsMarkedAndNotAskedAgain() {
        val now = 1_767_270_600L
        val r = store.add(capture(now = now - 60))
        store.markSent(r.key)
        val transport = FakeTransport()
        transport.getOverride = { Reply.Http(200, "{}") }
        assertEquals(1, ProcessingCheck.run(store, TEST_CONFIG, transport, now))
        assertTrue(store.get(r.key)!!.processingFailed)
        transport.gets.clear()
        assertEquals(0, ProcessingCheck.run(store, TEST_CONFIG, transport, now + 15 * 60))
        assertEquals("only the receipt is still looked for", listOf(receiptPath), transport.gets)
    }

    // ---- delivery receipts ------------------------------------------------------------------

    private val receiptPath = ".snapvault/delivered/a1b2c3d4.json"
    private val now = System.currentTimeMillis() / 1000

    private fun receipt(id: String = "a1b2c3d4", time: String = "2026-01-01T13:00:00Z", consumer: String = "\"my-sync\"") =
        """{"schema_version": 1, "id": "$id", "delivered_at": "$time", "consumer": $consumer}"""

    /** Answers like the Contents API: Base64 in lines of 60 characters. */
    private fun transportWith(receipt: String) = FakeTransport().apply {
        val content = Base64.getMimeEncoder(60, "\n".toByteArray()).encodeToString(receipt.toByteArray())
        getOverride = { if (it == receiptPath) Reply.Http(200, Json.stringify(mapOf("content" to content))) else null }
    }

    private fun sent(): QueueRecord = store.markSent(store.add(capture(now = now - 60)).key)!!

    @Test
    fun aReceiptMarksTheCaptureDeliveredAndEndsTheChecks() {
        val r = sent()
        store.markProcessingFailed(r.key) // failed at first, fixed later
        val transport = transportWith(receipt())
        assertEquals(1, ProcessingCheck.run(store, TEST_CONFIG, transport, now))
        val back = store.get(r.key)!!
        assertTrue(back.isDelivered)
        assertFalse(back.processingFailed)
        assertEquals(1_767_272_400L, back.deliveredAt)
        assertEquals("my-sync", back.deliveredTo)
        transport.gets.clear()
        assertEquals(0, ProcessingCheck.run(store, TEST_CONFIG, transport, now))
        assertTrue(transport.gets.isEmpty())
    }

    @Test
    fun aMissingReceiptChangesNothing() {
        val r = sent()
        assertEquals(0, ProcessingCheck.run(store, TEST_CONFIG, FakeTransport(), now))
        assertEquals(r.copy(lastCheckedAt = now), store.get(r.key))
    }

    @Test
    fun malformedReceiptsAreIgnored() {
        val r = sent()
        val bad = listOf(
            "", "not json", "[]", "{}",
            receipt(id = "0badf00d"),
            receipt(time = "yesterday"),
            receipt(time = "2026-13-01T13:00:00Z"),
            receipt(consumer = "\"\""),
            receipt(consumer = "7"),
            receipt().replace("\"schema_version\": 1", "\"schema_version\": 2"),
        )
        for (text in bad) {
            assertEquals(text, 0, ProcessingCheck.run(store, TEST_CONFIG, transportWith(text), now))
            val back = store.get(r.key)!!
            assertFalse(text, back.isDelivered)
            assertFalse(text, back.processingFailed)
        }
    }

    @Test
    fun receiptsAreLookedForLongerThanErrorsButNotForever() {
        sent()
        val day = 24L * 60 * 60
        val transport = FakeTransport()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now + 10 * day)
        assertEquals(listOf(receiptPath), transport.gets)
        transport.gets.clear()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now + 31 * day)
        assertTrue(transport.gets.isEmpty())
    }

    @Test
    fun aReceiptInAnotherRepositoryDoesNotCount() {
        val r = sent()
        store.update(r.copy(target = "someone/else@main"))
        val transport = transportWith(receipt())
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertFalse(receiptPath in transport.gets)
        assertFalse(store.get(r.key)!!.isDelivered)
    }

    @Test
    fun aRefusedSignInStopsTheRun() {
        repeat(3) { i -> store.markSent(store.add(capture(hex = "%08x".format(i + 1), now = now - 60)).key) }
        val transport = FakeTransport()
        transport.getOverride = { Reply.SignInRefused("no") }
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertEquals(1, transport.gets.size)
    }

    @Test
    fun onlyAuthorizationAndRateLimitRepliesAreFinal() {
        for (reply in listOf(Reply.Http(401), Reply.Http(403), Reply.Http(429), Reply.NetworkError("offline"), Reply.SignInRefused("no"))) {
            assertTrue("$reply", ProcessingCheck.isFinal(reply))
        }
        for (reply in listOf(Reply.Http(200), Reply.Http(404), Reply.Http(500))) {
            assertFalse("$reply", ProcessingCheck.isFinal(reply))
        }
    }

    private fun sentAt(id: Int, time: Long, target: String? = null): QueueRecord {
        val r = store.markSent(store.add(capture(hex = "%08x".format(id), now = time)).key)!!.copy(sentAt = time, target = target)
        store.update(r)
        return r
    }

    @Test
    fun capturesWaitingForAReceiptDoNotDelayErrorChecks() {
        val day = 24L * 60 * 60
        repeat(40) { i -> sentAt(i + 1, now - 10 * day - i) }
        val fresh = sentAt(0xff, now - 30)
        store.markProcessingChecked(listOf(fresh.key), now - 10) // looked at before the Action finished
        val transport = FakeTransport()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertTrue("inbox/${fresh.dirName}/ERROR.md" in transport.gets)
        assertEquals("two requests for the new one, one each for five old ones", 7, transport.gets.size)
    }

    @Test
    fun oldCapturesAreAskedAboutOnlyNowAndThen() {
        sentAt(1, now - 10L * 24 * 60 * 60)
        val transport = FakeTransport()
        for (t in listOf(0L, 60L, 14 * 60L, 15 * 60L)) ProcessingCheck.run(store, TEST_CONFIG, transport, now + t)
        assertEquals(2, transport.gets.size)
    }

    @Test
    fun anOfflineRunStopsAndDoesNotCountAsACheck() {
        val r = sentAt(1, now - 60)
        sentAt(2, now - 50)
        val transport = FakeTransport().apply { getOverride = { Reply.NetworkError("offline") } }
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertEquals(1, transport.gets.size)
        assertEquals(0L, store.get(r.key)!!.lastCheckedAt)
    }

    @Test
    fun theRepositoryNameMayDifferInCase() {
        val r = sent()
        store.update(r.copy(target = "Octo/Vault@main"))
        assertEquals(1, ProcessingCheck.run(store, TEST_CONFIG, transportWith(receipt()), now))
    }

    @Test
    fun theComputerStepIsShownOnlyWhereItCanBeReached() {
        val day = 24L * 60 * 60
        val waiting = sentAt(1, now - 60, "octo/vault@main")
        val tooOld = sentAt(2, now - 40 * day, "octo/vault@main")
        val elsewhere = sentAt(3, now - 60, "octo/other@main")
        val queued = store.add(capture(hex = "00000004", now = now))
        val before = listOf(waiting, tooOld, elsewhere, queued)
        assertTrue(ProcessingCheck.computerStepKeys(before, "octo/vault@main", now).isEmpty())
        val delivered = sentAt(5, now - 50 * day, "Octo/vault@main").copy(deliveredAt = now, deliveredTo = "x")
        assertEquals(
            setOf(waiting.key, queued.key, delivered.key),
            ProcessingCheck.computerStepKeys(before + delivered, "octo/vault@main", now),
        )
    }

    @Test
    fun theComputerStepFollowsTheRepositorySetNow() {
        val waiting = sentAt(1, now - 60, "octo/vault@main")
        val untargeted = sentAt(2, now - 60)
        val queued = store.add(capture(hex = "00000003", now = now))
        val delivered = sentAt(4, now - 60, "octo/vault@main").copy(deliveredAt = now, deliveredTo = "x")
        val all = listOf(waiting, untargeted, queued, delivered)
        fun keys(target: String?) = ProcessingCheck.computerStepKeys(all, target, now)

        assertEquals(all.map { it.key }.toSet(), keys("octo/vault@main"))
        // No receipt was ever seen in the new repository: only what already arrived keeps the step.
        assertEquals(setOf(delivered.key), keys("octo/other@main"))
        assertEquals(setOf(delivered.key), keys(null))

        // Once the new repository has had a receipt, captures sent to the old one still do not get the step.
        val there = sentAt(5, now - 60, "octo/other@main").copy(deliveredAt = now, deliveredTo = "x")
        assertEquals(
            setOf(untargeted.key, queued.key, delivered.key, there.key),
            ProcessingCheck.computerStepKeys(all + there, "octo/other@main", now),
        )
    }

    @Test
    fun theTargetIsReadFromTheSettingsWithoutAToken() {
        assertEquals("octo/vault@main", ProcessingCheck.targetOf("octo/vault", "main"))
        assertNull(ProcessingCheck.targetOf("", "main"))
    }

    @Test
    fun aRecentCaptureWhoseErrorWasSeenIsStillAskedAboutOften() {
        val r = sent()
        store.markProcessingFailed(r.key)
        val transport = FakeTransport()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        ProcessingCheck.run(store, TEST_CONFIG, transport, now + 60)
        assertEquals(listOf(receiptPath, receiptPath), transport.gets)
    }

    private fun oldCaptures(count: Int) =
        repeat(count) { i -> sentAt(i + 1, now - 10L * 24 * 60 * 60 - i) }

    @Test
    fun aReceiptForAnOldCaptureRaisesTheOldQuotaForThatRun() {
        oldCaptures(30)
        val transport = FakeTransport()
        transport.getOverride = { path ->
            val id = path.substringAfterLast('/').removeSuffix(".json")
            val content = Base64.getEncoder().encodeToString(receipt(id = id).toByteArray())
            Reply.Http(200, Json.stringify(mapOf("content" to content)))
        }
        assertEquals(20, ProcessingCheck.run(store, TEST_CONFIG, transport, now))
        assertEquals(20, transport.gets.size)
    }

    @Test
    fun withoutAnOldReceiptTheOldQuotaStaysSmall() {
        oldCaptures(30)
        val transport = FakeTransport()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertEquals(5, transport.gets.size)
    }

    @Test
    fun aCheckTimeInTheFutureDoesNotHoldBackAnOldCapture() {
        oldCaptures(6)
        val ahead = store.list().first { it.dirName.endsWith("-00000006") } // the oldest: first in line
        store.markProcessingChecked(listOf(ahead.key), now + 24 * 60 * 60) // the clock was set back since
        val transport = FakeTransport()
        ProcessingCheck.run(store, TEST_CONFIG, transport, now)
        assertTrue(".snapvault/delivered/00000006.json" in transport.gets)
    }

    @Test
    fun recordsWrittenBeforeReceiptsExistedStillLoad() {
        val r = sent()
        val old = QueueRecordJson.encode(r).lines().filterNot { "delivered_" in it }.joinToString("\n")
        assertFalse("delivered" in old)
        assertEquals(r, QueueRecordJson.decode(old))
    }
}
