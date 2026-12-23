package com.ironcoreapps.snapvault.core

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.ironcoreapps.snapvault.R
import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.QueueFile
import com.ironcoreapps.snapvault.data.QueueRecord
import com.ironcoreapps.snapvault.data.QueueStore
import com.ironcoreapps.snapvault.data.Settings
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Sends the queue to the repository in the background.
 *
 * - Network constraint `CONNECTED`: offline captures wait and go out on their own.
 * - Per capture: **prepare** (shrink to the size ceiling, hash) then **upload** ([CaptureUploader]:
 *   attachments → `capture.json` → `READY`). Both phases persist their progress, so an interrupted
 *   run continues where it stopped.
 * - Transient failures (network, 5xx, 409/422, rate limit) return `Result.retry()`: WorkManager backs
 *   off exponentially (30 s → 5 h). After [MAX_ATTEMPTS] pickups the capture is parked as an error
 *   and offers "Retry".
 * - Configuration problems (bad token, no access, repository not found) stop the run and mark the
 *   capture; saving settings re-queues those.
 * - Per-capture problems (file too large, rejected) mark only that capture; the rest continue.
 */
class UploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    override suspend fun getForegroundInfo(): ForegroundInfo = UploadNotification.info(
        applicationContext,
        applicationContext.getString(R.string.notif_title),
        applicationContext.getString(R.string.notif_preparing),
        null,
    )

    override suspend fun doWork(): Result {
        val settings = Settings(applicationContext)
        val config = settings.config() ?: run {
            Log.w(LOG_TAG, "not configured; nothing is sent")
            return Result.success() // waits until settings are saved
        }
        val store = QueueStore(applicationContext)
        store.sweepStaging() // folders of a share that was killed mid-save
        val limitBytes = settings.maxFileBytes
        // The transport renews a GitHub sign-in token by itself, also in the middle of a long upload.
        val uploader = CaptureUploader(settings.transport(), config, clientInfo())

        while (true) {
            val next = store.pending().firstOrNull() ?: return Result.success()
            val claimed = store.markSending(next.key) ?: continue
            Log.d(LOG_TAG, "sending ${claimed.key} files=${claimed.files.size} attempt=${claimed.attempts}")
            foreground(R.string.notif_title, claimed.title ?: claimed.dirName, null)

            val prepared = when (val step = prepare(claimed, store, limitBytes)) {
                is Prepared.Ready -> step.record
                is Prepared.Failed -> {
                    store.markError(claimed.key, step.kind, step.detail)
                    continue
                }
            }

            when (val result = uploader.upload(prepared) { store.update(it) }) {
                is CaptureUploader.Result.Done -> {
                    store.markSent(claimed.key)
                    Log.d(LOG_TAG, "in repository: ${claimed.key}")
                }
                is CaptureUploader.Result.Retry -> {
                    if (claimed.attempts >= MAX_ATTEMPTS) {
                        store.markError(claimed.key, result.kind, result.detail)
                        continue
                    }
                    store.markWaiting(claimed.key, result.kind, result.detail)
                    Log.w(LOG_TAG, "will retry ${claimed.key}: ${result.kind}")
                    return Result.retry()
                }
                is CaptureUploader.Result.Failed -> {
                    store.markError(claimed.key, result.kind, result.detail)
                    Log.w(LOG_TAG, "failed ${claimed.key}: ${result.kind}")
                    if (result.kind.configLevel) return Result.failure() // the rest would fail the same way
                }
            }
        }
    }

    private sealed interface Prepared {
        data class Ready(val record: QueueRecord) : Prepared
        data class Failed(val kind: FailureKind, val detail: String) : Prepared
    }

    /** Shrinks what exceeds the ceiling, then fixes size and SHA-256 of every attachment. */
    private suspend fun prepare(start: QueueRecord, store: QueueStore, limitBytes: Long): Prepared {
        var record = start
        for (index in record.files.indices) {
            val file = record.files[index]
            if (file.prepared) continue
            val local = File(file.path)
            if (!local.isFile) return Prepared.Failed(FailureKind.PREPARE_FAILED, "local file missing: ${file.name}")

            var result = file
            var path = local
            var note: String? = null
            when {
                ImageShrinker.isImage(file.mime) && local.length() > limitBytes -> {
                    foreground(R.string.notif_shrinking, file.name, null)
                    val shrunk = ImageShrinker.shrink(local, file.mime, limitBytes)
                    if (shrunk.shrunk) {
                        path = shrunk.file
                        note = shrunk.note
                        result = result.copy(mime = "image/jpeg", name = renamed(record, index, ".jpg"))
                    }
                }
                VideoShrinker.isVideo(file.mime) && local.length() > limitBytes -> {
                    foreground(R.string.notif_shrinking, file.name, 0)
                    val shrunk = VideoShrinker.shrink(applicationContext, local, file.mime, limitBytes) { percent ->
                        runCatching {
                            setForegroundAsync(
                                UploadNotification.info(
                                    applicationContext,
                                    applicationContext.getString(R.string.notif_shrinking),
                                    "${file.name} · $percent%",
                                    percent,
                                ),
                            )
                        }
                    }
                    if (shrunk.shrunk) {
                        path = shrunk.file
                        note = shrunk.note
                        result = result.copy(mime = "video/mp4", name = renamed(record, index, ".mp4"))
                    } else if (shrunk.note.isNotEmpty() && local.length() > limitBytes) {
                        return Prepared.Failed(FailureKind.TOO_LARGE, "${file.name}: ${shrunk.note}")
                    }
                }
            }

            val size = path.length()
            if (size > limitBytes) {
                return Prepared.Failed(
                    FailureKind.TOO_LARGE,
                    "${file.name}: ${SizeMath.mb(size)} > ${SizeMath.mb(limitBytes)}",
                )
            }
            result = result.copy(
                path = path.absolutePath,
                size = size,
                sha256 = Hashing.sha256Hex(path),
                prepared = true,
                shrinkNote = note,
            )
            record = record.copy(files = record.files.mapIndexed { i, f -> if (i == index) result else f })
            // The new path is durable first; only then does the original go.
            if (!store.commitPrepared(record, local.takeIf { path != local })) {
                return Prepared.Failed(FailureKind.PREPARE_FAILED, "queue record vanished: ${file.name}")
            }
        }
        return Prepared.Ready(record)
    }

    /** `<base><extension>` for a re-encoded attachment, still unique among the capture's other names. */
    private fun renamed(record: QueueRecord, index: Int, extension: String): String {
        val others = record.files.filterIndexed { i, _ -> i != index }.map { it.name.lowercase(java.util.Locale.ROOT) }.toSet()
        val base = record.files[index].name.substringBeforeLast('.', record.files[index].name)
        return AttachmentNames.unique(AttachmentNames.sanitize(base + extension), others)
    }

    private suspend fun foreground(titleRes: Int, text: String?, percent: Int?) {
        runCatching {
            setForeground(UploadNotification.info(applicationContext, applicationContext.getString(titleRes), text, percent))
        }.onFailure { Log.w(LOG_TAG, "could not show foreground notification: ${it.javaClass.simpleName}") }
    }

    private fun clientInfo(): ClientInfo {
        val version = runCatching {
            applicationContext.packageManager.getPackageInfo(applicationContext.packageName, 0).versionName
        }.getOrNull()?.takeIf { it.isNotBlank() } ?: "0"
        return ClientInfo(name = "snapvault-android", version = version, platform = "android")
    }

    companion object {
        const val WORK_NAME = "snapvault-upload"
        const val MAX_ATTEMPTS = 12

        /**
         * Recovers interrupted saves, then enqueues the worker if anything is pending. By default appended
         * behind a running one (and restarts a stuck one); recovery passes KEEP so that it never piles up.
         */
        fun start(context: Context, policy: ExistingWorkPolicy = ExistingWorkPolicy.APPEND_OR_REPLACE) {
            val store = QueueStore(context)
            store.sweepStaging()
            val pending = store.pending().size
            if (pending == 0) return
            val constraints = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
            val request = OneTimeWorkRequestBuilder<UploadWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
                .build()
            Log.d(LOG_TAG, "upload enqueued (pending=$pending)")
            WorkManager.getInstance(context).enqueueUniqueWork(WORK_NAME, policy, request)
        }

        /** "Retry" button: puts an errored capture back in the queue. */
        fun retry(context: Context, key: String) {
            QueueStore(context).requeue(key) ?: return
            start(context)
        }
    }
}
