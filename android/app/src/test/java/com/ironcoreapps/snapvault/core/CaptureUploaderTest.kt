package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.QueueRecord
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class CaptureUploaderTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val transport = FakeTransport()

    /** Latest persisted state; the real app writes this to the queue file. */
    private lateinit var saved: QueueRecord
    private val persistCalls = mutableListOf<QueueRecord>()

    private fun uploader(newId: () -> String = { "00000001" }) = CaptureUploader(transport, TEST_CONFIG, TEST_CLIENT, newId)

    private fun run(record: QueueRecord, uploader: CaptureUploader = uploader()): CaptureUploader.Result {
        saved = record
        return uploader.upload(record) { saved = it; persistCalls += it }
    }

    private fun twoFiles() = preparedRecord(
        tmp.root,
        files = linkedMapOf("photo.jpg" to byteArrayOf(1, 2, 3), "paper.pdf" to byteArrayOf(4, 5)),
        text = "https://example.com/a",
        note = "because",
    )

    @Test
    fun attachmentsFirstThenManifestThenReadyLast() {
        val record = twoFiles()
        val result = run(record)

        assertTrue(result is CaptureUploader.Result.Done)
        val dir = "inbox/${record.dirName}"
        assertEquals("20260101T123000Z-a1b2c3d4", record.dirName)
        assertEquals(
            listOf("$dir/photo.jpg", "$dir/paper.pdf", "$dir/capture.json", "$dir/READY"),
            transport.committed,
        )
    }

    @Test
    fun readyIsEmptyAndEveryCommitUsesTheSpecMessage() {
        val record = twoFiles()
        run(record)
        assertEquals(0, transport.bytesOf("inbox/${record.dirName}/READY").size)
        assertTrue(transport.attempts.all { it.message == "snapvault: capture a1b2c3d4" })
    }

    @Test
    fun attachmentBytesAreUploadedUnchanged() {
        val record = twoFiles()
        run(record)
        assertEquals(listOf<Byte>(1, 2, 3), transport.bytesOf("inbox/${record.dirName}/photo.jpg").toList())
    }

    @Test
    fun uploadedManifestIsSchemaValidAndMatchesTheDirectory() {
        val record = twoFiles()
        run(record)
        val bytes = transport.bytesOf("inbox/${record.dirName}/capture.json")
        @Suppress("UNCHECKED_CAST")
        val manifest = Json.parse(String(bytes, Charsets.UTF_8)) as Map<String, Any?>
        assertEquals(emptyList<String>(), SchemaCheck.validate(manifest, record.dirName))
        assertEquals("url", manifest["kind"])
    }

    @Test
    fun finalRecordHasEverythingMarkedUploaded() {
        val result = run(twoFiles()) as CaptureUploader.Result.Done
        assertTrue(result.record.files.all { it.uploaded })
        assertTrue(result.record.manifestUploaded)
        assertTrue(result.record.readyUploaded)
        assertEquals(saved, result.record)
    }

    @Test
    fun readyIsNeverPublishedWhenTheManifestFails() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("capture.json")) Reply.Http(503) else Reply.Http(201) }
        val result = run(record)

        assertTrue(result is CaptureUploader.Result.Retry)
        assertFalse(transport.committed.any { it.endsWith("/READY") })
        assertFalse(transport.attempts.any { it.path.endsWith("/READY") }) // not even attempted
    }

    @Test
    fun readyIsNeverPublishedWhenAnAttachmentFails() {
        transport.putHandler = { _, path -> if (path.endsWith("paper.pdf")) Reply.Http(500) else Reply.Http(201) }
        run(twoFiles())
        assertFalse(transport.attempts.any { it.path.endsWith("/READY") || it.path.endsWith("capture.json") })
    }

    @Test
    fun resumesAtTheFirstMissingFileAfterAPartialUpload() {
        val record = twoFiles()
        // First run: the second attachment fails with a server error.
        transport.putHandler = { _, path -> if (path.endsWith("paper.pdf")) Reply.Http(502) else Reply.Http(201) }
        val first = run(record)
        assertTrue(first is CaptureUploader.Result.Retry)
        assertEquals(listOf(true, false), saved.files.map { it.uploaded })

        // Second run starts from what was persisted and the server is healthy again.
        transport.putHandler = { _, _ -> Reply.Http(201) }
        val second = run(saved)
        assertTrue(second is CaptureUploader.Result.Done)

        val dir = "inbox/${record.dirName}"
        assertEquals(listOf("$dir/photo.jpg", "$dir/paper.pdf", "$dir/capture.json", "$dir/READY"), transport.committed)
        assertEquals("photo.jpg must be sent exactly once", 1, transport.attempts.count { it.path.endsWith("photo.jpg") })
    }

    @Test
    fun resumeAfterManifestUploadedOnlySendsReady() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("/READY")) Reply.Http(503) else Reply.Http(201) }
        assertTrue(run(record) is CaptureUploader.Result.Retry)
        assertTrue(saved.manifestUploaded)
        assertFalse(saved.readyUploaded)

        transport.putHandler = { _, _ -> Reply.Http(201) }
        assertTrue(run(saved) is CaptureUploader.Result.Done)
        assertEquals(1, transport.attempts.count { it.path.endsWith("capture.json") })
        assertEquals(2, transport.attempts.count { it.path.endsWith("/READY") })
    }

    @Test
    fun aRetriedManifestIsByteIdentical() {
        val record = twoFiles()
        var manifestAttempts = 0
        transport.putHandler = { _, path ->
            if (path.endsWith("capture.json") && manifestAttempts++ == 0) Reply.Http(503) else Reply.Http(201)
        }
        run(record)
        run(saved)
        val manifests = transport.attempts.filter { it.path.endsWith("capture.json") }
        assertEquals(2, manifests.size)
        assertEquals(manifests[0].bytes.toList(), manifests[1].bytes.toList())
    }

    /** An earlier run already checked the ID, so files under this capture's folder are its own. */
    private fun interrupted() = twoFiles().copy(idChecked = true, target = CaptureUploader.targetOf(TEST_CONFIG))

    @Test
    fun anAttachmentThatLandedBeforeTheAppWasInterruptedCountsAsDone() {
        val record = interrupted()
        val photo = "inbox/${record.dirName}/photo.jpg"
        // It is in the repository with the very same bytes, but our record does not know.
        transport.existingBytes[photo] = byteArrayOf(1, 2, 3)
        transport.putHandler = { _, path -> if (path == photo) Reply.Http(422, "{\"message\":\"Invalid request. \\\"sha\\\" wasn't supplied.\"}") else Reply.Http(201) }
        val result = run(record)
        assertTrue(result is CaptureUploader.Result.Done)
        assertTrue((result as CaptureUploader.Result.Done).record.files.all { it.uploaded })
        assertEquals("the 422 path was exercised", 1, transport.attempts.count { it.path == photo })
    }

    @Test
    fun aConflictWithoutAnExistingFileIsRetried() {
        transport.putHandler = { _, _ -> Reply.Http(409, "{\"message\":\"is at abc but expected def\"}") }
        val result = run(twoFiles())
        assertTrue(result is CaptureUploader.Result.Retry)
        assertEquals(FailureKind.CONFLICT, (result as CaptureUploader.Result.Retry).kind)
        assertEquals(1, transport.attempts.size)
    }

    @Test
    fun aTakenIdIsReplacedBeforeTheFirstPut() {
        val record = twoFiles()
        transport.existing += ".snapvault/processed/a1b2c3d4.json"
        val result = run(record, uploader(newId = { "0badf00d" }))

        assertTrue(result is CaptureUploader.Result.Done)
        val done = (result as CaptureUploader.Result.Done).record
        assertEquals("0badf00d", done.captureId)
        assertEquals("20260101T123000Z-0badf00d", done.dirName)
        assertTrue(transport.committed.all { it.startsWith("inbox/20260101T123000Z-0badf00d/") })
        assertEquals(".snapvault/processed/0badf00d.json", transport.gets.last { it.startsWith(".snapvault") })
        assertEquals("snapvault: capture 0badf00d", transport.attempts.first().message)
        @Suppress("UNCHECKED_CAST")
        val manifest = Json.parse(String(transport.bytesOf("inbox/${done.dirName}/capture.json"))) as Map<String, Any?>
        assertEquals("0badf00d", manifest["id"])
        assertEquals(emptyList<String>(), SchemaCheck.validate(manifest, done.dirName))
    }

    @Test
    fun theIdIsNotChangedOnceUploadingStarted() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("paper.pdf")) Reply.Http(503) else Reply.Http(201) }
        run(record)
        transport.existing += ".snapvault/processed/a1b2c3d4.json"
        transport.putHandler = { _, _ -> Reply.Http(201) }
        val second = run(saved, uploader(newId = { "0badf00d" })) as CaptureUploader.Result.Done
        assertEquals("a1b2c3d4", second.record.captureId)
    }

    @Test
    fun theIdCheckRunsOncePerCapture() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("capture.json")) Reply.Http(503) else Reply.Http(201) }
        run(record)
        transport.putHandler = { _, _ -> Reply.Http(201) }
        run(saved)
        assertEquals(1, transport.gets.count { it.startsWith(".snapvault/processed/") })
    }

    @Test
    fun badTokenIsPermanentAndNothingElseIsSent() {
        transport.putHandler = { _, _ -> Reply.Http(401, "{\"message\":\"Bad credentials\"}") }
        val result = run(twoFiles())
        assertTrue(result is CaptureUploader.Result.Failed)
        assertEquals(FailureKind.BAD_TOKEN, (result as CaptureUploader.Result.Failed).kind)
        assertEquals(1, transport.attempts.size)
    }

    @Test
    fun networkErrorIsATransientRetryAndKeepsProgress() {
        transport.putHandler = { n, _ -> if (n == 1) Reply.NetworkError("timeout") else Reply.Http(201) }
        val result = run(twoFiles())
        assertTrue(result is CaptureUploader.Result.Retry)
        assertEquals(FailureKind.NETWORK, (result as CaptureUploader.Result.Retry).kind)
        assertEquals(listOf(true, false), saved.files.map { it.uploaded })
    }

    @Test
    fun anUnpreparedAttachmentIsNotUploaded() {
        val record = twoFiles()
        val broken = record.copy(files = record.files.map { it.copy(prepared = false) })
        val result = run(broken)
        assertTrue(result is CaptureUploader.Result.Failed)
        assertEquals(FailureKind.PREPARE_FAILED, (result as CaptureUploader.Result.Failed).kind)
        assertTrue(transport.attempts.isEmpty())
    }

    @Test
    fun aMissingLocalFileFailsInsteadOfPublishingAHalfCapture() {
        val record = twoFiles()
        java.io.File(record.files[1].path).delete()
        val result = run(record)
        assertTrue(result is CaptureUploader.Result.Failed)
        assertFalse(transport.attempts.any { it.path.endsWith("capture.json") || it.path.endsWith("/READY") })
    }

    @Test
    fun textOnlyCaptureNeedsNoAttachments() {
        val record = preparedRecord(tmp.root, text = "just a thought")
        val result = run(record)
        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals(listOf("inbox/${record.dirName}/capture.json", "inbox/${record.dirName}/READY"), transport.committed)
    }

    @Test
    fun persistIsCalledAfterEverySuccessfulPutBeforeTheNextOne() {
        run(twoFiles())
        // target + id check + manifest bytes + 2 files + manifest + READY = 7 persisted states.
        assertEquals(7, persistCalls.size)
        assertEquals(listOf(true, true), persistCalls[4].files.map { it.uploaded })
    }

    private fun b64(bytes: ByteArray) = java.util.Base64.getEncoder().encodeToString(bytes)

    // ---- content verification after 409/422 -------------------------------------------------

    @Test
    fun anExistingFileWithDifferentContentBlocksReadyAndFails() {
        val record = interrupted()
        val photo = "inbox/${record.dirName}/photo.jpg"
        transport.existingBytes[photo] = byteArrayOf(9, 9, 9) // same name, other bytes
        transport.putHandler = { _, path -> if (path == photo) Reply.Http(422, "{\"message\":\"sha wasn't supplied\"}") else Reply.Http(201) }
        val result = run(record)

        assertTrue(result is CaptureUploader.Result.Failed)
        assertEquals(FailureKind.CONTENT_MISMATCH, (result as CaptureUploader.Result.Failed).kind)
        assertFalse(transport.attempts.any { it.path.endsWith("/READY") || it.path.endsWith("capture.json") })
        assertFalse(saved.files[0].uploaded)
    }

    @Test
    fun anExistingFileWithTheSameBytesButAnotherSizeIsNotAccepted() {
        val record = twoFiles()
        val photo = "inbox/${record.dirName}/photo.jpg"
        // the right sha is reported with a wrong size: never trusted
        transport.getOverride = { path ->
            if (path == photo) Reply.Http(200, "{\"sha\":\"${Hashing.gitBlobSha1(byteArrayOf(1, 2, 3))}\",\"size\":99}") else null
        }
        transport.putHandler = { _, path -> if (path == photo) Reply.Http(409) else Reply.Http(201) }
        val result = run(record)
        assertEquals(FailureKind.CONTENT_MISMATCH, (result as CaptureUploader.Result.Failed).kind)
    }

    @Test
    fun anExistingFileWithoutAShaInTheReplyIsNotAccepted() {
        val record = interrupted()
        transport.existing += "inbox/${record.dirName}/photo.jpg"
        transport.putHandler = { _, path -> if (path.endsWith("photo.jpg")) Reply.Http(422) else Reply.Http(201) }
        val result = run(record)
        assertEquals(FailureKind.CONTENT_MISMATCH, (result as CaptureUploader.Result.Failed).kind)
    }

    @Test
    fun anExistingManifestWithDifferentBytesFails() {
        val record = interrupted()
        val manifest = "inbox/${record.dirName}/capture.json"
        transport.existingBytes[manifest] = "{}".toByteArray()
        transport.putHandler = { _, path -> if (path == manifest) Reply.Http(422) else Reply.Http(201) }
        val result = run(record)
        assertEquals(FailureKind.CONTENT_MISMATCH, (result as CaptureUploader.Result.Failed).kind)
        assertFalse(transport.attempts.any { it.path.endsWith("/READY") })
    }

    @Test
    fun anExistingManifestWithTheStoredBytesCountsAsDone() {
        val record = twoFiles()
        val manifest = "inbox/${record.dirName}/capture.json"
        transport.putHandler = { _, path -> if (path == manifest) Reply.Http(503) else Reply.Http(201) }
        run(record)
        transport.existingBytes[manifest] = java.util.Base64.getDecoder().decode(saved.manifestB64)
        transport.putHandler = { _, path -> if (path == manifest) Reply.Http(422) else Reply.Http(201) }
        assertTrue(run(saved) is CaptureUploader.Result.Done)
    }

    // ---- target binding ---------------------------------------------------------------------

    @Test
    fun uploadFlagsAreBoundToTheTargetAndResetWhenItChanges() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("paper.pdf")) Reply.Http(503) else Reply.Http(201) }
        run(record)
        assertEquals("octo/vault@main", saved.target)
        assertEquals(listOf(true, false), saved.files.map { it.uploaded })

        // Same record, another repository: nothing counted as uploaded there.
        val otherRepo = CaptureUploader(transport, TEST_CONFIG.copy(repo = "other"), TEST_CLIENT) { "00000001" }
        transport.putHandler = { _, _ -> Reply.Http(201) }
        transport.attempts.clear()
        transport.committed.clear() // the other repository is empty
        val result = otherRepo.upload(saved) { saved = it }
        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals("octo/other@main", saved.target)
        val dir = "inbox/${record.dirName}"
        assertEquals(
            listOf("$dir/photo.jpg", "$dir/paper.pdf", "$dir/capture.json", "$dir/READY"),
            transport.attempts.map { it.path },
        )
    }

    @Test
    fun aChangedBranchAlsoStartsOver() {
        val record = twoFiles()
        run(record)
        transport.attempts.clear()
        transport.committed.clear() // the other branch has none of it
        val otherBranch = CaptureUploader(transport, TEST_CONFIG.copy(branch = "dev"), TEST_CLIENT)
        // a record that claims to be complete for main is not complete for dev
        val result = otherBranch.upload(saved.copy(readyUploaded = true)) { saved = it }
        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals(4, transport.attempts.count { it.path.startsWith("inbox/") })
    }

    @Test
    fun aLegacyRecordWithoutATargetIsBoundToTheCurrentOne() {
        val r = twoFiles()
        val record = r.copy(idChecked = true, files = r.files.map { it.copy(uploaded = true) })
        transport.existingBytes["inbox/${r.dirName}/photo.jpg"] = byteArrayOf(1, 2, 3)
        transport.existingBytes["inbox/${r.dirName}/paper.pdf"] = byteArrayOf(4, 5)
        assertTrue(run(record) is CaptureUploader.Result.Done)
        assertEquals("octo/vault@main", saved.target)
        assertEquals(listOf("capture.json", "READY"), transport.attempts.map { it.path.substringAfterLast('/') })
    }

    @Test
    fun aLegacySentFlagWithoutATargetPublishesNothing() {
        val r = everythingButReady().copy(target = null, readyUploaded = true)
        assertTrue(run(r) is CaptureUploader.Result.Done)
        assertTrue(transport.attempts.isEmpty())
    }

    // ---- files vanishing before READY -------------------------------------------------------

    @Test
    fun readyIsWithheldAndTheMissingFileUploadedAgain() {
        val record = twoFiles()
        val photo = "inbox/${record.dirName}/photo.jpg"
        // Deleted in the repository right after our manifest PUT.
        transport.putHandler = { _, path ->
            if (path.endsWith("capture.json")) transport.committed.remove(photo)
            Reply.Http(201)
        }
        val first = run(record)
        assertTrue(first is CaptureUploader.Result.Retry)
        assertFalse(transport.attempts.any { it.path.endsWith("/READY") })
        assertEquals(listOf(false, true), saved.files.map { it.uploaded })
        assertTrue(saved.manifestUploaded)

        transport.putHandler = { _, _ -> Reply.Http(201) }
        assertTrue(run(saved) is CaptureUploader.Result.Done)
        assertEquals(2, transport.attempts.count { it.path == photo })
        assertTrue(transport.committed.last().endsWith("/READY"))
    }

    @Test
    fun aVanishedManifestIsUploadedAgainBeforeReady() {
        val record = everythingButReady()
        val dir = "inbox/${record.dirName}"
        transport.existingBytes["$dir/photo.jpg"] = byteArrayOf(1, 2, 3)
        transport.existingBytes["$dir/paper.pdf"] = byteArrayOf(4, 5)
        assertTrue(run(record) is CaptureUploader.Result.Retry)
        assertFalse(saved.manifestUploaded)
        assertTrue(transport.attempts.isEmpty())
        assertTrue(run(saved) is CaptureUploader.Result.Done)
        assertEquals(listOf("capture.json", "READY"), transport.attempts.map { it.path.substringAfterLast('/') })
    }

    @Test
    fun anExistingReadyThatIsNotEmptyIsNotAccepted() {
        val record = everythingButReady()
        val dir = "inbox/${record.dirName}"
        transport.existingBytes["$dir/READY"] = "x".toByteArray()
        transport.putHandler = { _, _ -> Reply.Http(422, "{\"message\":\"already exists\"}") }
        assertEquals(FailureKind.CONTENT_MISMATCH, (run(record) as CaptureUploader.Result.Failed).kind)
    }

    // ---- switching targets back and forth ---------------------------------------------------

    private val other = TEST_CONFIG.copy(repo = "other")

    /** Publishes to main, then moves to the other repository where the ID is taken and replaced. */
    private fun publishedThenMoved(): QueueRecord {
        transport.putHandler = { _, path -> if (path.endsWith("/READY")) Reply.Http(503) else Reply.Http(201) }
        run(twoFiles())
        transport.committed.clear() // the other repository is empty, except for that ID
        transport.existing += ".snapvault/processed/a1b2c3d4.json"
        CaptureUploader(transport, other, TEST_CLIENT) { "0badf00d" }.upload(saved) { saved = it }
        assertEquals("0badf00d", saved.captureId)
        assertEquals("a1b2c3d4", saved.targetIds["octo/vault@main"])
        transport.existing.clear()
        transport.committed.clear()
        transport.attempts.clear()
        transport.putHandler = { _, _ -> Reply.Http(201) }
        return saved
    }

    @Test
    fun returningToATargetWithReadySendsNothing() {
        val record = publishedThenMoved()
        transport.existing += "inbox/20260101T123000Z-a1b2c3d4/READY" // it had landed after all
        val result = run(record) as CaptureUploader.Result.Done
        assertEquals("a1b2c3d4", result.record.captureId)
        assertTrue(result.record.readyUploaded)
        assertTrue(transport.attempts.isEmpty())
    }

    @Test
    fun returningToATargetThatProcessedItSendsNothing() {
        val record = publishedThenMoved()
        transport.existing += ".snapvault/processed/a1b2c3d4.json"
        assertTrue(run(record) is CaptureUploader.Result.Done)
        assertTrue(transport.attempts.isEmpty())
    }

    @Test
    fun returningToAnUnpublishedTargetReusesItsId() {
        val record = publishedThenMoved()
        val result = run(record) as CaptureUploader.Result.Done
        assertEquals("a1b2c3d4", result.record.captureId)
        assertEquals("0badf00d", result.record.targetIds["octo/other@main"])
        assertTrue(transport.attempts.all { it.path.startsWith("inbox/20260101T123000Z-a1b2c3d4/") })
    }

    // ---- the same repository in another spelling --------------------------------------------

    @Test
    fun anotherSpellingOfTheSameRepositoryDoesNotPublishTwice() {
        // Typed as "Octo/VAULT" by hand; READY landed but its reply was lost. Then picked from GitHub's list.
        val record = everythingButReady().copy(target = "Octo/VAULT@main")
        val dir = "inbox/${record.dirName}"
        transport.existingBytes["$dir/READY"] = ByteArray(0)
        transport.putHandler = { _, _ -> Reply.Http(422) }
        val result = run(record, uploader(newId = { "0badf00d" }))
        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals("a1b2c3d4", result.record.captureId)
        assertTrue(transport.attempts.all { it.path == "$dir/READY" })
    }

    @Test
    fun aHalfSentCaptureContinuesAfterTheSpellingChanged() {
        val r = twoFiles()
        val dir = "inbox/${r.dirName}"
        val record = r.copy(target = "Octo/VAULT@main", idChecked = true, files = r.files.mapIndexed { i, f -> f.copy(uploaded = i == 0) })
        transport.existingBytes["$dir/photo.jpg"] = byteArrayOf(1, 2, 3)
        val result = run(record, uploader(newId = { "0badf00d" }))
        assertTrue(result is CaptureUploader.Result.Done)
        assertEquals(listOf("$dir/paper.pdf", "$dir/capture.json", "$dir/READY"), transport.committed)
    }

    @Test
    fun anEarlierTargetIsFoundInAnySpelling() {
        // Two old entries for one repository (an older app told them apart): either may be the published one.
        val record = publishedThenMoved().copy(
            targetIds = linkedMapOf("Octo/VAULT@main" to "a1b2c3d4", "octo/Vault@main" to "11111111"),
        )
        transport.existing += ".snapvault/processed/a1b2c3d4.json"
        val result = run(record) as CaptureUploader.Result.Done
        assertEquals("a1b2c3d4", result.record.captureId)
        assertTrue(transport.attempts.isEmpty())
    }

    @Test
    fun branchNamesStayCaseSensitive() {
        val record = everythingButReady().copy(target = "octo/vault@Main")
        assertTrue(run(record) is CaptureUploader.Result.Done)
        assertEquals("octo/vault@main", saved.target)
        assertEquals(4, transport.attempts.size) // everything is sent again: "Main" is another branch
    }

    // ---- ID collisions ----------------------------------------------------------------------

    @Test
    fun anExistingInboxFolderForTheIdCountsAsTaken() {
        val record = twoFiles()
        transport.existing += "inbox/${record.dirName}/capture.json" // somebody's folder with this very name
        val result = run(record, uploader(newId = { "0badf00d" })) as CaptureUploader.Result.Done
        assertEquals("0badf00d", result.record.captureId)
        assertTrue(transport.committed.all { it.startsWith("inbox/20260101T123000Z-0badf00d/") })
    }

    @Test
    fun whenNoFreeIdExistsTheCaptureFailsInsteadOfOverwriting() {
        val record = twoFiles()
        transport.getOverride = { path -> if (path.startsWith(".snapvault/processed/")) Reply.Http(200, "{}") else null }
        val result = run(record, uploader(newId = { "0badf00d" }))
        assertTrue(result is CaptureUploader.Result.Failed)
        assertTrue(transport.attempts.isEmpty())
    }

    // ---- READY reply lost -------------------------------------------------------------------

    private fun everythingButReady(): QueueRecord {
        val r = twoFiles()
        return r.copy(
            target = "octo/vault@main",
            idChecked = true,
            manifestUploaded = true,
            manifestB64 = b64("{}".toByteArray()),
            files = r.files.map { it.copy(uploaded = true) },
        )
    }

    @Test
    fun readyIsNotWrittenAloneWhenTheFolderWasAlreadyProcessed() {
        val record = everythingButReady()
        transport.existing += ".snapvault/processed/${record.captureId}.json" // the Action finished and removed the folder
        val result = run(record)
        assertTrue(result is CaptureUploader.Result.Done)
        assertTrue((result as CaptureUploader.Result.Done).record.readyUploaded)
        assertTrue(transport.attempts.isEmpty())
    }

    @Test
    fun readyIsNotWrittenAloneWhenTheFolderIsGoneAndNothingWasProcessed() {
        val result = run(everythingButReady())
        assertTrue(result is CaptureUploader.Result.Retry)
        assertTrue(transport.attempts.isEmpty())
        assertTrue(saved.files.none { it.uploaded })
        assertFalse(saved.manifestUploaded)
    }

    @Test
    fun readyThatLandedWithALostReplyIsAcceptedByItsEmptyBlob() {
        val record = everythingButReady()
        val dir = "inbox/${record.dirName}"
        transport.existingBytes["$dir/READY"] = ByteArray(0)
        transport.putHandler = { _, _ -> Reply.Http(422) }
        assertTrue(run(record) is CaptureUploader.Result.Done)
    }

    // ---- manifest bytes ---------------------------------------------------------------------

    @Test
    fun theManifestIsStoredBeforeTheFirstPutAndSurvivesAnAppUpdate() {
        val record = twoFiles()
        transport.putHandler = { _, path -> if (path.endsWith("capture.json")) Reply.Http(503) else Reply.Http(201) }
        var storedBeforeFirstPut = false
        persistCalls.clear()
        run(record)
        storedBeforeFirstPut = persistCalls.indexOfFirst { it.manifestB64 != null } < persistCalls.indexOfFirst { it.files[0].uploaded }
        assertTrue(storedBeforeFirstPut)

        // The app was updated: another client version would build a different manifest.
        val updated = CaptureUploader(transport, TEST_CONFIG, ClientInfo("snapvault-android", "9.9.9", "android")) { "00000001" }
        transport.putHandler = { _, _ -> Reply.Http(201) }
        assertTrue(updated.upload(saved) { saved = it } is CaptureUploader.Result.Done)
        val manifests = transport.attempts.filter { it.path.endsWith("capture.json") }
        assertEquals(manifests[0].bytes.toList(), manifests[1].bytes.toList())
        assertTrue(String(manifests[1].bytes).contains("1.2.3"))
    }

    // ---- error text -------------------------------------------------------------------------

    @Test
    fun theTokenNeverAppearsInAResultDetail() {
        transport.putHandler = { _, _ -> Reply.Http(400, "{\"message\":\"bad header Authorization: Bearer ${TEST_CONFIG.token} ${TEST_CONFIG.token}\"}") }
        val failed = run(twoFiles()) as CaptureUploader.Result.Failed
        assertFalse(failed.detail.contains(TEST_CONFIG.token))
        assertFalse(failed.detail.contains("TESTTOKEN"))
    }
}
