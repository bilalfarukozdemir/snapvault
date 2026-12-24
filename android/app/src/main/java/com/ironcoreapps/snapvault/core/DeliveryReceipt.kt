package com.ironcoreapps.snapvault.core

import java.time.Instant
import java.util.Base64

/** `.snapvault/delivered/<id>.json`, see "Delivery receipts" in SPEC.md. */
data class DeliveryReceipt(val deliveredAt: Long, val consumer: String) {

    companion object {
        private const val DIR = ".snapvault/delivered"
        private const val MAX_CONSUMER = 60
        private val UTC_SECONDS = Regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")

        fun path(captureId: String) = "$DIR/$captureId.json"

        /** Reads a Contents API reply body. Returns null for anything that is not a valid receipt for [captureId]. */
        fun parse(body: String, captureId: String): DeliveryReceipt? = runCatching {
            val content = (Json.parse(body) as Map<*, *>)["content"] as String
            val receipt = Json.parse(String(Base64.getMimeDecoder().decode(content), Charsets.UTF_8)) as Map<*, *>
            if (receipt["schema_version"] != 1L || receipt["id"] != captureId) return null
            val time = (receipt["delivered_at"] as String).takeIf { UTC_SECONDS.matches(it) } ?: return null
            val consumer = (receipt["consumer"] as String).filterNot { it.isISOControl() }.trim().take(MAX_CONSUMER)
            if (consumer.isEmpty()) return null
            DeliveryReceipt(Instant.parse(time).epochSecond, consumer)
        }.getOrNull()
    }
}
