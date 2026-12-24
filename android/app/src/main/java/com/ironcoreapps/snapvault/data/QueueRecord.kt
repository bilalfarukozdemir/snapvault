package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.AttachmentNames
import com.ironcoreapps.snapvault.core.CaptureId
import java.time.Instant

/** Why an upload did not (yet) succeed. The UI maps each kind to a localized message. */
enum class FailureKind(
    /** Caused by settings (token, repository), not by this capture; fixing settings re-queues it. */
    val configLevel: Boolean = false,
) {
    BAD_TOKEN(configLevel = true),
    FORBIDDEN(configLevel = true),
    NOT_FOUND(configLevel = true),

    /** GitHub refuses to renew the sign-in for a reason that waiting does not fix (e.g. wrong client id). */
    SIGNIN_REFUSED(configLevel = true),
    TOO_LARGE,
    REJECTED,
    PREPARE_FAILED,

    /** A file already in the repository differs from the local one (or the inbox folder vanished). */
    CONTENT_MISMATCH,
    NETWORK,
    SERVER,
    CONFLICT,
    RATE_LIMITED,
}

enum class Status { PENDING, SENDING, SENT, ERROR }

/**
 * One attachment in the queue.
 *
 * [name] is the final, SPEC-conformant name in the capture directory. [size] and [sha256] describe
 * the exact bytes that will be uploaded and are only valid once [prepared] is true (after any
 * shrinking). [uploaded] is persisted after every successful PUT, which is what makes a partial
 * upload resumable.
 */
data class QueueFile(
    val name: String,
    val mime: String,
    val size: Long,
    val originalSize: Long,
    /** Absolute local path: `filesDir/queue/<key>/<file>`. */
    val path: String,
    val sha256: String? = null,
    val prepared: Boolean = false,
    val uploaded: Boolean = false,
    val shrinkNote: String? = null,
)

/** A file copied from a share intent or picker, before it gets a queue name. */
data class FileDraft(val path: String, val displayName: String, val mime: String, val size: Long)

/** One capture waiting for (or past) upload. One share = one record = one `inbox/<dir>/`. */
data class QueueRecord(
    /** Local folder name; stays constant even if [captureId] is regenerated before the first PUT. */
    val key: String,
    /** The eight lowercase hex digits in `capture.json` and the directory name. */
    val captureId: String,
    /** Creation time, UTC epoch seconds (SPEC: the directory timestamp equals `created_at`). */
    val createdAt: Long,
    val text: String? = null,
    /** Set when the shared text is exactly one http(s) URL. */
    val url: String? = null,
    /** Local display title only; SPEC has no title field. */
    val title: String? = null,
    /** The user's reason for capturing; becomes the manifest `note`. */
    val note: String = "",
    val sourceApp: String? = null,
    val files: List<QueueFile> = emptyList(),
    val status: Status = Status.PENDING,
    val attempts: Int = 0,
    val errorKind: FailureKind? = null,
    val errorDetail: String? = null,
    /** The processed-ID collision check ran (or was unnecessary). */
    val idChecked: Boolean = false,
    val manifestUploaded: Boolean = false,
    val readyUploaded: Boolean = false,
    val sentAt: Long? = null,
    /** An `ERROR.md` appeared in the repository for this capture. */
    val processingFailed: Boolean = false,
    /** `owner/repo@branch` the upload flags refer to; flags are void for any other target. */
    val target: String? = null,
    /** Capture ID claimed per earlier target, so returning to one never publishes the capture twice. */
    val targetIds: Map<String, String> = emptyMap(),
    /** Base64 of the exact `capture.json` bytes, fixed before the first PUT and reused by every retry. */
    val manifestB64: String? = null,
    /** Last time [ProcessingCheck][com.ironcoreapps.snapvault.core.ProcessingCheck] looked at this record (epoch s). */
    val lastCheckedAt: Long = 0,
    /** From the delivery receipt: when a program on the user's computer stored the capture (epoch s). */
    val deliveredAt: Long? = null,
    /** From the delivery receipt: the name of that program. */
    val deliveredTo: String? = null,
) {
    /** Directory below `inbox/`. */
    val dirName: String get() = CaptureId.dirName(createdAt, captureId)

    /** Manifest `kind`: url, else text, else file. */
    val kind: String
        get() = when {
            url != null -> "url"
            !text.isNullOrBlank() -> "text"
            else -> "file"
        }

    val totalBytes: Long get() = files.sumOf { it.size }

    val isSent: Boolean get() = status == Status.SENT

    val isDelivered: Boolean get() = isSent && deliveredAt != null

    val anythingUploaded: Boolean get() = files.any { it.uploaded } || manifestUploaded || readyUploaded

    companion object {
        /** Same grammar as `url` in spec/capture.schema.json: a host is mandatory. */
        private val URL_PATTERN = Regex(
            "^https?://(?:[^\\s/?#@]+@)?(?:\\[[0-9a-fA-F:.]+\\]|[^\\s/?#:@\\[\\]]+)(?::[0-9]+)?(?:[/?#]\\S*)?$",
        )

        /** The trimmed text when it is exactly one http(s) URL, else null. */
        fun extractUrl(text: String?): String? = text?.trim()?.takeIf { URL_PATTERN.matches(it) }

        fun newCapture(
            text: String?,
            title: String?,
            note: String,
            sourceApp: String?,
            drafts: List<FileDraft>,
            nowSeconds: Long = Instant.now().epochSecond,
            hexId: String = CaptureId.newHex(),
        ): QueueRecord {
            val names = AttachmentNames.uniqueAll(drafts.map { AttachmentNames.sanitize(it.displayName) })
            val files = drafts.mapIndexed { i, d ->
                QueueFile(
                    name = names[i],
                    mime = d.mime.ifBlank { "application/octet-stream" },
                    size = d.size,
                    originalSize = d.size,
                    path = d.path,
                )
            }
            val cleanText = text?.trim()?.takeIf { it.isNotEmpty() }
            return QueueRecord(
                key = CaptureId.dirName(nowSeconds, hexId),
                captureId = hexId,
                createdAt = nowSeconds,
                text = cleanText,
                url = extractUrl(cleanText),
                title = title?.trim()?.takeIf { it.isNotEmpty() },
                note = note.trim(),
                sourceApp = sourceApp?.trim()?.takeIf { it.isNotEmpty() },
                files = files,
            )
        }
    }
}
