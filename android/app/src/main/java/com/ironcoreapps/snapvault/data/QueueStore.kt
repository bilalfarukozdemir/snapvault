package com.ironcoreapps.snapvault.data

import android.content.Context
import com.ironcoreapps.snapvault.core.Json
import com.ironcoreapps.snapvault.core.Redact
import java.io.File
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/**
 * Local queue: `filesDir/queue/<key>/record.json` plus the payload files.
 *
 * No Room: the queue is small and a JSON file per capture keeps the build simple. Every write goes
 * through a temp file + atomic rename so a process kill cannot leave a half-written record (resuming
 * a partial upload depends on the `uploaded` flags being intact). One process-wide lock guards all
 * instances (the Worker, the activities and the check each build their own [QueueStore]); call from
 * an IO dispatcher.
 */
class QueueStore(private val root: File) {

    /** Test hook: called after each payload file was taken into staging (to simulate a process death). */
    internal var onFileStaged: (File) -> Unit = {}

    constructor(context: Context) : this(File(context.filesDir, "queue"))

    /**
     * Persists the record and its payload files as one unit: everything is assembled in a staging
     * folder and becomes visible through a single rename. The record and the source paths are written
     * to staging **before** any file moves, so [sweepStaging] can finish an add the process died in.
     */
    fun add(record: QueueRecord): QueueRecord = synchronized(LOCK) {
        root.mkdirs()
        val finalDir = File(root, record.key)
        check(!finalDir.exists()) { "queue record already exists" }
        val staging = File(root, record.key + STAGING_SUFFIX)
        staging.deleteRecursively()
        check(staging.mkdirs()) { "could not create queue folder" }
        try {
            val stored = record.copy(
                files = record.files.map { f -> f.copy(path = File(finalDir, File(f.path).name).absolutePath) },
            )
            val journal = File(staging, SOURCES_FILE)
            journal.writeText(Json.stringify(record.files.map { it.path }), Charsets.UTF_8)
            writeRecordFile(File(staging, RECORD_FILE), stored)
            val sources = ArrayList<File>()
            for (f in record.files) {
                val source = File(f.path)
                val inPlace = File(staging, source.name)
                if (!source.renameTo(inPlace)) source.copyTo(inPlace, overwrite = true)
                if (source.exists()) sources += source
                onFileStaged(inPlace)
            }
            journal.delete()
            moveAtomically(staging, finalDir)
            sources.forEach { it.delete() }
            stored
        } catch (e: Exception) {
            // Moved files are lost to the staging folder only if rename succeeded; restore them.
            record.files.forEach { f ->
                val source = File(f.path)
                val inStaging = File(staging, source.name)
                if (!source.exists() && inStaging.exists()) inStaging.renameTo(source)
            }
            staging.deleteRecursively()
            throw e
        }
    }

    /** Overwrites an existing record; a record deleted meanwhile is not resurrected. */
    fun update(record: QueueRecord): Unit = synchronized(LOCK) {
        if (File(root, record.key).isDirectory) write(record)
    }

    /**
     * Persists a record whose file was replaced by a smaller copy, then deletes the [obsolete] original.
     * False (and the original kept) when the record no longer exists.
     */
    fun commitPrepared(record: QueueRecord, obsolete: File?): Boolean = synchronized(LOCK) {
        if (!File(root, record.key).isDirectory) return false
        write(record)
        obsolete?.delete()
        true
    }

    fun get(key: String): QueueRecord? = synchronized(LOCK) { read(File(root, key)) }

    fun list(): List<QueueRecord> = synchronized(LOCK) {
        (root.listFiles() ?: emptyArray())
            .filter { it.isDirectory && !it.name.endsWith(STAGING_SUFFIX) }
            .mapNotNull { read(it) }
            .sortedWith(compareByDescending<QueueRecord> { it.createdAt }.thenByDescending { it.key })
    }

    /** Pending work, oldest first. */
    fun pending(): List<QueueRecord> =
        list().filter { it.status == Status.PENDING || it.status == Status.SENDING }.reversed()

    fun delete(key: String): Unit = synchronized(LOCK) {
        File(root, key).deleteRecursively()
    }

    /**
     * Recovers staging folders a killed process left behind: the capture goes into the queue. Payload
     * files are never deleted; only folders that hold none are removed. Returns the folders handled.
     */
    fun sweepStaging(): Int = synchronized(LOCK) {
        (root.listFiles() ?: emptyArray())
            .filter { it.isDirectory && it.name.endsWith(STAGING_SUFFIX) }
            .count { runCatching { recover(it) }.getOrDefault(false) }
    }

    private fun recover(staging: File): Boolean {
        val key = staging.name.removeSuffix(STAGING_SUFFIX)
        val finalDir = File(root, key)
        if (finalDir.exists()) return false
        val record = read(staging)
        if (record != null) {
            // Finish the moves. A source that still exists wins over a possibly half-written copy.
            val journal = File(staging, SOURCES_FILE)
            val sources = if (journal.isFile) Json.parse(journal.readText(Charsets.UTF_8)) as List<*> else emptyList<Any>()
            for (path in sources) {
                val source = File(path as? String ?: continue)
                if (!source.isFile) continue
                val inPlace = File(staging, source.name)
                if (!source.renameTo(inPlace)) {
                    source.copyTo(inPlace, overwrite = true)
                    source.delete()
                }
            }
            journal.delete()
            moveAtomically(staging, finalDir)
            return true
        }
        // No usable record: queue whatever payload is there as a new file capture.
        val orphans = staging.listFiles().orEmpty()
            .filter { it.isFile && it.name != SOURCES_FILE && !it.name.startsWith(RECORD_FILE) }
            .sortedBy { it.name }
        if (orphans.isEmpty()) return staging.deleteRecursively()
        val drafts = orphans.map { FileDraft(it.absolutePath, it.name, "application/octet-stream", it.length()) }
        val rebuilt = QueueRecord.newCapture(null, orphans.first().name, "", null, drafts)
        add(rebuilt)
        return staging.deleteRecursively()
    }

    /** Claims the record for sending and counts the attempt. Null if it no longer exists. */
    fun markSending(key: String): QueueRecord? = modify(key) {
        it.copy(status = Status.SENDING, attempts = it.attempts + 1)
    }

    /** Transient failure: stays in the queue, the reason is shown, WorkManager retries. */
    fun markWaiting(key: String, kind: FailureKind, detail: String): QueueRecord? = modify(key) {
        it.copy(status = Status.PENDING, errorKind = kind, errorDetail = clean(detail))
    }

    fun markError(key: String, kind: FailureKind, detail: String): QueueRecord? = modify(key) {
        it.copy(status = Status.ERROR, errorKind = kind, errorDetail = clean(detail))
    }

    /** Everything is in the repository: payload files are deleted, the record stays as read-only history. */
    fun markSent(key: String): QueueRecord? = synchronized(LOCK) {
        val dir = File(root, key)
        val current = read(dir) ?: return null
        val sent = current.copy(
            status = Status.SENT,
            errorKind = null,
            errorDetail = null,
            files = current.files.map { it.copy(path = "") },
            sentAt = System.currentTimeMillis() / 1000,
        )
        write(sent) // persisted first; only then are the payload files removed
        dir.listFiles()?.filter { it.name != RECORD_FILE }?.forEach { it.deleteRecursively() }
        sent
    }

    /** "Retry" for an errored record: starts over, keeping already uploaded files. */
    fun requeue(key: String): QueueRecord? = modify(key) {
        if (it.status != Status.ERROR) it else it.copy(status = Status.PENDING, attempts = 0, errorKind = null, errorDetail = null)
    }

    /** After a settings change, errors caused by token/repository get another chance. Returns the count. */
    fun requeueConfigErrors(): Int = synchronized(LOCK) {
        var count = 0
        for (record in list()) {
            if (record.status == Status.ERROR && record.errorKind?.configLevel == true) {
                write(record.copy(status = Status.PENDING, attempts = 0, errorKind = null, errorDetail = null))
                count++
            }
        }
        count
    }

    fun markProcessingFailed(key: String): QueueRecord? = modify(key) { it.copy(processingFailed = true) }

    /** A delivery receipt also proves that processing succeeded in the end, so an earlier failure flag goes away. */
    fun markDelivered(key: String, deliveredAt: Long, consumer: String): QueueRecord? = modify(key) {
        it.copy(deliveredAt = deliveredAt, deliveredTo = consumer, processingFailed = false)
    }

    /** Remembers when the processing check last looked at these records (rotation). */
    fun markProcessingChecked(keys: Collection<String>, nowSeconds: Long): Unit = synchronized(LOCK) {
        for (key in keys) modify(key) { it.copy(lastCheckedAt = nowSeconds) }
    }

    private fun modify(key: String, change: (QueueRecord) -> QueueRecord): QueueRecord? = synchronized(LOCK) {
        val current = read(File(root, key)) ?: return null
        val changed = change(current)
        write(changed)
        changed
    }

    private fun clean(detail: String): String = Redact.scrub(detail).take(MAX_DETAIL)

    private fun write(record: QueueRecord) {
        val dir = File(root, record.key).apply { mkdirs() }
        writeRecordFile(File(dir, RECORD_FILE), record)
    }

    private fun writeRecordFile(target: File, record: QueueRecord) {
        val temp = File(target.parentFile, "$RECORD_FILE.tmp")
        temp.writeText(QueueRecordJson.encode(record), Charsets.UTF_8)
        moveAtomically(temp, target)
    }

    private fun moveAtomically(from: File, to: File) {
        try {
            Files.move(from.toPath(), to.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } catch (e: AtomicMoveNotSupportedException) {
            Files.move(from.toPath(), to.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
    }

    private fun read(dir: File): QueueRecord? {
        val file = File(dir, RECORD_FILE)
        if (!file.isFile) return null
        return QueueRecordJson.decode(file.readText(Charsets.UTF_8))
    }

    private companion object {
        const val RECORD_FILE = "record.json"
        const val STAGING_SUFFIX = ".adding"
        const val SOURCES_FILE = "sources.json"
        const val MAX_DETAIL = 300

        /** One lock for the whole process, whichever component built the [QueueStore]. */
        val LOCK = Any()
    }
}
