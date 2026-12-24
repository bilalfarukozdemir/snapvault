package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.Json

/** On-disk format of a queue record (`record.json`). Pure Kotlin so it can be unit-tested. */
object QueueRecordJson {

    fun encode(r: QueueRecord): String {
        val m = LinkedHashMap<String, Any?>()
        m["key"] = r.key
        m["capture_id"] = r.captureId
        m["created_at"] = r.createdAt
        m["text"] = r.text
        m["url"] = r.url
        m["title"] = r.title
        m["note"] = r.note
        m["source_app"] = r.sourceApp
        m["status"] = r.status.name
        m["attempts"] = r.attempts
        m["error_kind"] = r.errorKind?.name
        m["error_detail"] = r.errorDetail
        m["id_checked"] = r.idChecked
        m["manifest_uploaded"] = r.manifestUploaded
        m["ready_uploaded"] = r.readyUploaded
        m["sent_at"] = r.sentAt
        m["processing_failed"] = r.processingFailed
        m["target"] = r.target
        m["target_ids"] = r.targetIds
        m["manifest_b64"] = r.manifestB64
        m["last_checked_at"] = r.lastCheckedAt
        m["delivered_at"] = r.deliveredAt
        m["delivered_to"] = r.deliveredTo
        m["files"] = r.files.map { f ->
            linkedMapOf<String, Any?>(
                "name" to f.name,
                "mime" to f.mime,
                "size" to f.size,
                "original_size" to f.originalSize,
                "path" to f.path,
                "sha256" to f.sha256,
                "prepared" to f.prepared,
                "uploaded" to f.uploaded,
                "shrink_note" to f.shrinkNote,
            )
        }
        return Json.stringify(m, indent = 2)
    }

    /** Returns null for unreadable or structurally invalid input. */
    fun decode(text: String): QueueRecord? = runCatching {
        @Suppress("UNCHECKED_CAST")
        val m = Json.parse(text) as Map<String, Any?>
        @Suppress("UNCHECKED_CAST")
        val files = (m["files"] as? List<Map<String, Any?>> ?: emptyList()).map { f ->
            QueueFile(
                name = f["name"] as String,
                mime = f["mime"] as String,
                size = (f["size"] as Number).toLong(),
                originalSize = (f["original_size"] as? Number)?.toLong() ?: (f["size"] as Number).toLong(),
                path = f["path"] as? String ?: "",
                sha256 = f["sha256"] as? String,
                prepared = f["prepared"] as? Boolean ?: false,
                uploaded = f["uploaded"] as? Boolean ?: false,
                shrinkNote = f["shrink_note"] as? String,
            )
        }
        QueueRecord(
            key = m["key"] as String,
            captureId = m["capture_id"] as String,
            createdAt = (m["created_at"] as Number).toLong(),
            text = m["text"] as? String,
            url = m["url"] as? String,
            title = m["title"] as? String,
            note = m["note"] as? String ?: "",
            sourceApp = m["source_app"] as? String,
            files = files,
            status = (m["status"] as? String)?.let { name -> Status.values().firstOrNull { it.name == name } }
                ?: Status.PENDING,
            attempts = (m["attempts"] as? Number)?.toInt() ?: 0,
            errorKind = (m["error_kind"] as? String)?.let { name -> FailureKind.values().firstOrNull { it.name == name } },
            errorDetail = m["error_detail"] as? String,
            idChecked = m["id_checked"] as? Boolean ?: false,
            manifestUploaded = m["manifest_uploaded"] as? Boolean ?: false,
            readyUploaded = m["ready_uploaded"] as? Boolean ?: false,
            sentAt = (m["sent_at"] as? Number)?.toLong(),
            processingFailed = m["processing_failed"] as? Boolean ?: false,
            target = m["target"] as? String,
            targetIds = (m["target_ids"] as? Map<*, *>).orEmpty().entries
                .mapNotNull { (k, v) -> if (k is String && v is String) k to v else null }.toMap(),
            manifestB64 = m["manifest_b64"] as? String,
            lastCheckedAt = (m["last_checked_at"] as? Number)?.toLong() ?: 0L,
            deliveredAt = (m["delivered_at"] as? Number)?.toLong(),
            deliveredTo = m["delivered_to"] as? String,
        )
    }.getOrNull()
}
