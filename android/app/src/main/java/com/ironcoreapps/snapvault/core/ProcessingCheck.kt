package com.ironcoreapps.snapvault.core

import android.content.Context
import android.util.Log
import com.ironcoreapps.snapvault.data.QueueRecord
import com.ironcoreapps.snapvault.data.QueueStore
import com.ironcoreapps.snapvault.data.Settings

/**
 * Looks for `inbox/<dir>/ERROR.md`: SPEC.md says a capture the Action could not process stays in
 * the inbox with that file. Captures that were processed are deleted (or moved), so a missing
 * ERROR.md proves nothing — only the failure case is reported.
 *
 * Also looks for the optional delivery receipt a program on the user's computer may leave. A missing
 * or malformed receipt changes nothing on the screen.
 *
 * Kept deliberately small: only recent captures, at most [MAX_PER_RUN] of them per run (two requests
 * each), and the run stops at the first authorization or rate limit problem. Captures are visited in
 * rotation (least recently checked first), so a busy queue cannot starve the older ones.
 */
object ProcessingCheck {

    private const val MAX_AGE_SECONDS = 3L * 24 * 60 * 60

    /** Longer than for errors: the computer may be off for days. */
    private const val MAX_RECEIPT_AGE_SECONDS = 30L * 24 * 60 * 60
    private const val MAX_PER_RUN = 10

    /** Call from an IO dispatcher. Returns how many captures changed. */
    fun run(context: Context, transport: GitHubTransport? = null): Int {
        val settings = Settings(context)
        val config = settings.config() ?: return 0
        return run(QueueStore(context), config, transport ?: settings.transport(), System.currentTimeMillis() / 1000)
    }

    fun run(store: QueueStore, config: RepoConfig, transport: GitHubTransport, now: Long): Int {
        val target = CaptureUploader.targetOf(config)
        val candidates = store.list()
            .filter { it.isSent && (wantsReceipt(it, target, now) || wantsErrorCheck(it, now)) }
            .sortedWith(compareBy({ it.lastCheckedAt }, { it.createdAt }))
            .take(MAX_PER_RUN)
        var changed = 0
        val visited = ArrayList<String>()
        for (record in candidates) {
            if (wantsReceipt(record, target, now)) {
                val reply = transport.getContents(config, DeliveryReceipt.path(record.captureId))
                if (mustStop(reply)) break
                val receipt = (reply as? Reply.Http)?.takeIf { it.code == 200 }
                    ?.let { DeliveryReceipt.parse(it.body, record.captureId) }
                if (receipt != null) {
                    store.markDelivered(record.key, receipt.deliveredAt, receipt.consumer)
                    changed++
                    continue // Delivered means processed: there is no error to look for.
                }
            }
            if (wantsErrorCheck(record, now)) {
                val reply = transport.getContents(config, "${CaptureUploader.INBOX_DIR}/${record.dirName}/ERROR.md")
                if (mustStop(reply)) break
                if (reply is Reply.Http && reply.code == 200) {
                    store.markProcessingFailed(record.key)
                    changed++
                }
            }
            visited += record.key
        }
        store.markProcessingChecked(visited, now)
        return changed
    }

    private fun age(record: QueueRecord, now: Long) = now - (record.sentAt ?: record.createdAt)

    private fun wantsErrorCheck(record: QueueRecord, now: Long) =
        !record.processingFailed && !record.isDelivered && age(record, now) < MAX_AGE_SECONDS

    /** Receipts are looked up by ID alone, so only in the repository the capture was sent to. */
    private fun wantsReceipt(record: QueueRecord, target: String, now: Long) =
        !record.isDelivered && (record.target == null || record.target == target) &&
            age(record, now) < MAX_RECEIPT_AGE_SECONDS

    /** Going on would fail the same way for every other capture. */
    internal fun isFinal(reply: Reply): Boolean = reply is Reply.SignInRefused ||
        (reply is Reply.Http && (reply.code == 401 || reply.code == 403 || reply.rateLimited))

    private fun mustStop(reply: Reply): Boolean {
        if (!isFinal(reply)) return false
        if (reply is Reply.Http) Log.w(LOG_TAG, "processing check stopped: HTTP ${reply.code}")
        return true
    }
}
