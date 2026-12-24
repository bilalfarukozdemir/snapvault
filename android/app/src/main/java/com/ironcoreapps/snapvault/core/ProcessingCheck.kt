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
 * Kept deliberately small: at most [MAX_PER_RUN] recent captures per run (two requests each), and the
 * run stops at the first problem that would hit every other request too. Captures are visited in
 * rotation (least recently checked first), so a busy queue cannot starve the older ones. Captures too
 * old for an error check wait for a receipt only; they have their own small quota and are asked about
 * less often, so they never delay an error message. The quota grows for a run that finds an old receipt:
 * the computer was probably off for days and more are waiting.
 */
object ProcessingCheck {

    private const val MAX_AGE_SECONDS = 3L * 24 * 60 * 60

    /** Longer than for errors: the computer may be off for days. */
    private const val MAX_RECEIPT_AGE_SECONDS = 30L * 24 * 60 * 60
    private const val MAX_PER_RUN = 10
    private const val MAX_OLD_PER_RUN = 5
    private const val MAX_OLD_BACKLOG_PER_RUN = 20
    private const val OLD_INTERVAL_SECONDS = 15L * 60

    /** Call from an IO dispatcher. Returns how many captures changed. */
    fun run(context: Context, transport: GitHubTransport? = null): Int {
        val settings = Settings(context)
        val config = settings.config() ?: return 0
        return run(QueueStore(context), config, transport ?: settings.transport(), System.currentTimeMillis() / 1000)
    }

    fun run(store: QueueStore, config: RepoConfig, transport: GitHubTransport, now: Long): Int {
        val target = CaptureUploader.targetOf(config)
        val (recent, older) = store.list()
            .filter { it.isSent && (wantsReceipt(it, target, now) || wantsErrorCheck(it, now)) }
            // A check time in the future means the clock was set back: it says nothing.
            .sortedWith(compareBy({ if (it.lastCheckedAt > now) 0L else it.lastCheckedAt }, { it.createdAt }))
            .partition { age(it, now) < MAX_AGE_SECONDS }
        val candidates = recent.take(MAX_PER_RUN) +
            older.filter { now - it.lastCheckedAt !in 0 until OLD_INTERVAL_SECONDS }.take(MAX_OLD_BACKLOG_PER_RUN)
        var changed = 0
        var oldAsked = 0
        var oldQuota = MAX_OLD_PER_RUN
        val visited = ArrayList<String>()
        for (record in candidates) {
            val old = age(record, now) >= MAX_AGE_SECONDS
            if (old && oldAsked++ >= oldQuota) break // Old ones come last.
            if (wantsReceipt(record, target, now)) {
                val reply = transport.getContents(config, DeliveryReceipt.path(record.captureId))
                if (mustStop(reply)) break
                val receipt = (reply as? Reply.Http)?.takeIf { it.code == 200 }
                    ?.let { DeliveryReceipt.parse(it.body, record.captureId) }
                if (receipt != null) {
                    store.markDelivered(record.key, receipt.deliveredAt, receipt.consumer)
                    changed++
                    if (old) oldQuota = MAX_OLD_BACKLOG_PER_RUN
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
        !record.isDelivered && (record.target == null || CaptureUploader.sameTarget(record.target, target)) &&
            age(record, now) < MAX_RECEIPT_AGE_SECONDS

    /** The repository set now, as a record's target; null while none is set. Does not touch the token. */
    fun targetOf(repository: String, branch: String): String? =
        RepoSpec.parse(repository)?.let { CaptureUploader.targetOf(RepoConfig(it.first, it.second, branch, "")) }

    /**
     * Keys of the captures whose status shows the "on your computer" step: those that got there, and those
     * that still can because the repository set now ([target]) has had a receipt before and is where they
     * are or will be. Without any receipt nobody sees it.
     */
    fun computerStepKeys(records: List<QueueRecord>, target: String?, now: Long): Set<String> {
        val served = records.filter { it.isDelivered }
        val servedTargets = served.mapNotNull { it.target }
        // Receipts of captures stored without a target cannot be placed: if there are only those, they count.
        val seenHere = target != null && served.isNotEmpty() &&
            (servedTargets.isEmpty() || servedTargets.any { CaptureUploader.sameTarget(it, target) })
        return records.filter { r ->
            r.isDelivered || seenHere && (
                !r.isSent || age(r, now) < MAX_RECEIPT_AGE_SECONDS &&
                    (r.target == null || CaptureUploader.sameTarget(r.target, target.orEmpty()))
                )
        }.mapTo(HashSet()) { it.key }
    }

    /** Going on would fail the same way for every other capture. */
    internal fun isFinal(reply: Reply): Boolean = when (reply) {
        is Reply.SignInRefused, is Reply.NetworkError -> true
        is Reply.Http -> reply.code == 401 || reply.code == 403 || reply.code == 429 || reply.rateLimited
    }

    private fun mustStop(reply: Reply): Boolean {
        if (!isFinal(reply)) return false
        if (reply is Reply.Http) Log.w(LOG_TAG, "processing check stopped: HTTP ${reply.code}")
        return true
    }
}
