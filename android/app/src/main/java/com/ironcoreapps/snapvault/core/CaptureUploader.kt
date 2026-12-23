package com.ironcoreapps.snapvault.core

import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.QueueRecord
import java.io.File
import java.util.Base64

/**
 * Publishes one capture to `inbox/<YYYYMMDDTHHMMSSZ>-<8hex>/` through the Contents API.
 *
 * Order (SPEC.md: never publish READY before all content is present):
 * 1. every attachment, in queue order
 * 2. `capture.json`
 * 3. the empty `READY` file, last
 *
 * Each successful PUT is persisted through [persist] **before** the next one starts, so after a
 * crash, a network drop or a backoff the next run continues at the first missing file instead of
 * starting over. The payload is never altered between attempts (SPEC: a retry reuses ID and payload):
 * the manifest bytes are fixed and stored with the record before the first PUT.
 *
 * The upload flags belong to one target (`owner/repo@branch`); for any other target they are void and
 * the capture starts over. The ID claimed in each target is remembered: returning to a target where the
 * capture is already published (processed record or READY) sends nothing. A file that "already exists"
 * only counts as done when its git blob SHA and size equal the local bytes.
 *
 * Pure Kotlin on top of [GitHubTransport]: unit-tested with a fake transport.
 */
class CaptureUploader(
    private val transport: GitHubTransport,
    private val config: RepoConfig,
    private val client: ClientInfo,
    private val newId: () -> String = { CaptureId.newHex() },
) {

    sealed interface Result {
        val record: QueueRecord

        /** Everything including READY is in the repository. */
        data class Done(override val record: QueueRecord) : Result

        /** Transient problem: try again later, progress so far is saved. */
        data class Retry(override val record: QueueRecord, val kind: FailureKind, val detail: String) : Result

        /** Permanent problem: needs the user (token, repository, file size, …). */
        data class Failed(override val record: QueueRecord, val kind: FailureKind, val detail: String) : Result
    }

    private sealed interface Probe {
        object Exists : Probe
        object Missing : Probe
        class Stop(val outcome: Outcome) : Probe
    }

    fun upload(start: QueueRecord, persist: (QueueRecord) -> Unit): Result {
        var rec = start
        fun save(next: QueueRecord) {
            rec = next
            persist(next)
        }
        fun stopOn(outcome: Outcome): Result? = when (outcome) {
            Outcome.Success -> null
            is Outcome.Retry -> Result.Retry(rec, outcome.kind, scrub(outcome.detail))
            is Outcome.Fatal -> Result.Failed(rec, outcome.kind, scrub(outcome.detail))
        }
        fun failed(kind: FailureKind, detail: String) = Result.Failed(rec, kind, scrub(detail))

        rec.files.firstOrNull { !it.prepared || it.sha256 == null }?.let {
            return failed(FailureKind.PREPARE_FAILED, "attachment ${it.name} was not prepared")
        }

        // Flags only describe the target they were earned on. A record without one (older app) is bound
        // to the current target as it is.
        val target = targetOf(config)
        val previous = rec.target
        if (previous == null) {
            save(rec.copy(target = target))
        } else if (!sameTarget(previous, target)) {
            // An ID is only "claimed" in a target once it passed the collision check there.
            val known = if (rec.idChecked) rec.targetIds + (previous to rec.captureId) else rec.targetIds
            // Newest first. Older apps could store one repository in two spellings, each with its own ID.
            val earlierIds = known.entries.filter { sameTarget(it.key, target) }.map { it.value }.distinct().reversed()
            if (earlierIds.isEmpty()) {
                save(resetFor(rec, target).copy(targetIds = known))
            } else {
                val clean = resetFor(rec, target).copy(targetIds = known, idChecked = true)
                for (earlierId in earlierIds) {
                    val back = clean.copy(captureId = earlierId)
                    val published = when (val p = probe("$PROCESSED_DIR/$earlierId.json")) {
                        is Probe.Stop -> return stopOn(p.outcome)!!
                        Probe.Exists -> true
                        Probe.Missing -> when (val q = probe("$INBOX_DIR/${back.dirName}/$READY_NAME")) {
                            is Probe.Stop -> return stopOn(q.outcome)!!
                            Probe.Exists -> true
                            Probe.Missing -> false
                        }
                    }
                    if (published) {
                        save(
                            back.copy(
                                files = back.files.map { it.copy(uploaded = true) },
                                manifestUploaded = true,
                                readyUploaded = true,
                            ),
                        )
                        return Result.Done(rec)
                    }
                }
                save(clean.copy(captureId = earlierIds.first()))
            }
        }

        // IDs are unique for the repository's lifetime, including after deletion: a folder in inbox/ or a
        // completion record in .snapvault/processed/ means the ID is taken. Only possible before the first PUT.
        if (!rec.idChecked) {
            if (!rec.anythingUploaded) {
                var regenerated = 0
                while (true) {
                    val taken = when (val p = probe("$PROCESSED_DIR/${rec.captureId}.json")) {
                        is Probe.Stop -> return stopOn(p.outcome)!!
                        Probe.Exists -> true
                        Probe.Missing -> when (val q = probe("$INBOX_DIR/${rec.dirName}")) {
                            is Probe.Stop -> return stopOn(q.outcome)!!
                            Probe.Exists -> true
                            Probe.Missing -> false
                        }
                    }
                    if (!taken) break
                    if (++regenerated > MAX_ID_REGENERATIONS) {
                        return failed(FailureKind.REJECTED, "no unused capture id found")
                    }
                    save(rec.copy(captureId = newId()))
                }
            }
            save(rec.copy(idChecked = true))
        }

        // The manifest is fixed now, before any byte leaves the device.
        if (!rec.manifestUploaded && rec.manifestB64 == null) {
            val bytes = ManifestBuilder.build(rec, client).toByteArray(Charsets.UTF_8)
            save(rec.copy(manifestB64 = Base64.getEncoder().encodeToString(bytes)))
        }

        for ((index, file) in rec.files.withIndex().toList()) {
            if (file.uploaded) continue
            val local = File(file.path)
            if (!local.isFile) {
                return failed(FailureKind.PREPARE_FAILED, "local file missing: ${file.name}")
            }
            stopOn(publish(rec, file.name, Payload.LocalFile(local)))?.let { return it }
            save(rec.copy(files = rec.files.mapIndexed { i, f -> if (i == index) f.copy(uploaded = true) else f }))
        }

        if (!rec.manifestUploaded) {
            val manifest = Base64.getDecoder().decode(checkNotNull(rec.manifestB64))
            stopOn(publish(rec, MANIFEST_NAME, Payload.Bytes(manifest)))?.let { return it }
            save(rec.copy(manifestUploaded = true))
        }

        if (!rec.readyUploaded) {
            // Last look right before READY: every required file must still be there. The reply to an earlier
            // READY may have been lost while the Action already processed and removed the folder.
            val listing = transport.getContents(config, "$INBOX_DIR/${rec.dirName}")
            val present: Set<String>
            if (listing is Reply.Http && listing.code == 404) {
                when (val marker = probe("$PROCESSED_DIR/${rec.captureId}.json")) {
                    is Probe.Stop -> return stopOn(marker.outcome)!!
                    Probe.Exists -> {
                        save(rec.copy(readyUploaded = true)) // processed already: nothing left to publish
                        return Result.Done(rec)
                    }
                    Probe.Missing -> present = emptySet()
                }
            } else {
                stopOn(ErrorClassifier.classify(listing))?.let { return it }
                present = namesIn((listing as Reply.Http).body)
                    ?: return Result.Retry(rec, FailureKind.SERVER, "unreadable folder listing")
            }
            // With READY already there, the PUT below answers 422 and the empty blob is verified instead.
            if (READY_NAME !in present) {
                val missing = (rec.files.map { it.name } + MANIFEST_NAME).filterNot { it in present }.toSet()
                if (missing.isNotEmpty()) {
                    save(
                        rec.copy(
                            files = rec.files.map { if (it.name in missing) it.copy(uploaded = false) else it },
                            manifestUploaded = MANIFEST_NAME !in missing,
                        ),
                    )
                    return Result.Retry(rec, FailureKind.CONFLICT, "files disappeared before READY; uploading again")
                }
            }
            // No `sha` is ever sent: this PUT can only create READY, never overwrite it.
            stopOn(publish(rec, READY_NAME, Payload.Bytes(ByteArray(0))))?.let { return it }
            save(rec.copy(readyUploaded = true))
        }
        return Result.Done(rec)
    }

    private fun probe(path: String): Probe {
        val reply = transport.getContents(config, path)
        if (reply is Reply.Http && reply.code == 404) return Probe.Missing
        return when (val outcome = ErrorClassifier.classify(reply)) {
            Outcome.Success -> Probe.Exists
            else -> Probe.Stop(outcome)
        }
    }

    /** Entry names of a Contents API directory listing; null if the body is not one. */
    private fun namesIn(body: String): Set<String>? = runCatching {
        (Json.parse(body) as List<*>).mapNotNull { (it as? Map<*, *>)?.get("name") as? String }.toSet()
    }.getOrNull()

    private fun publish(rec: QueueRecord, name: String, payload: Payload): Outcome {
        val path = "$INBOX_DIR/${rec.dirName}/$name"
        val outcome = ErrorClassifier.classify(
            transport.putFile(config, path, payload, "snapvault: capture ${rec.captureId}"),
        )
        if (outcome is Outcome.Retry && outcome.kind == FailureKind.CONFLICT) {
            // 409/422 also means "already exists": an earlier attempt may have landed right before the
            // app was interrupted and could not record it. Only identical content counts as done.
            val existing = transport.getContents(config, path)
            if (existing is Reply.Http && existing.code in 200..299) return verifySame(name, existing, payload)
        }
        return outcome
    }

    private fun verifySame(name: String, reply: Reply.Http, payload: Payload): Outcome {
        val expectedSha: String
        val expectedSize: Long
        when (payload) {
            is Payload.Bytes -> {
                expectedSha = Hashing.gitBlobSha1(payload.bytes)
                expectedSize = payload.bytes.size.toLong()
            }
            is Payload.LocalFile -> {
                expectedSha = Hashing.gitBlobSha1(payload.file)
                expectedSize = payload.file.length()
            }
        }
        val remote = runCatching {
            @Suppress("UNCHECKED_CAST")
            Json.parse(reply.body) as? Map<String, Any?>
        }.getOrNull()
        val sha = (remote?.get("sha") as? String)?.lowercase()
        val size = (remote?.get("size") as? Number)?.toLong()
        return if (sha == expectedSha && size == expectedSize) {
            Outcome.Success
        } else {
            Outcome.Fatal(FailureKind.CONTENT_MISMATCH, "$name already exists in the repository with different content")
        }
    }

    private fun resetFor(rec: QueueRecord, target: String): QueueRecord = rec.copy(
        target = target,
        files = rec.files.map { it.copy(uploaded = false) },
        idChecked = false,
        manifestUploaded = false,
        readyUploaded = false,
        manifestB64 = null,
    )

    private fun scrub(text: String) = Redact.scrub(text, config.token)

    companion object {
        const val INBOX_DIR = "inbox"
        const val PROCESSED_DIR = ".snapvault/processed"
        const val MANIFEST_NAME = "capture.json"
        const val READY_NAME = "READY"
        private const val MAX_ID_REGENERATIONS = 5

        /** What upload flags are bound to. */
        fun targetOf(config: RepoConfig) = "${config.owner}/${config.repo}@${config.branch}"

        /** GitHub ignores case in owner and repository names, but not in branch names. */
        fun sameTarget(a: String, b: String): Boolean =
            a.substringBefore('@').equals(b.substringBefore('@'), ignoreCase = true) &&
                a.substringAfter('@', "") == b.substringAfter('@', "")
    }
}
