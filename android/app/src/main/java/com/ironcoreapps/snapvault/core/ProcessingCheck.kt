package com.ironcoreapps.snapvault.core

import android.content.Context
import android.util.Log
import com.ironcoreapps.snapvault.data.QueueStore
import com.ironcoreapps.snapvault.data.Settings

/**
 * Looks for `inbox/<dir>/ERROR.md`: SPEC.md says a capture the Action could not process stays in
 * the inbox with that file. Captures that were processed are deleted (or moved), so a missing
 * ERROR.md proves nothing — the only thing reported is the failure case.
 *
 * Kept deliberately small: only recent captures, at most [MAX_PER_RUN] requests per run, and the
 * run stops at the first authorization problem. Captures are visited in rotation (least recently
 * checked first), so a busy queue cannot starve the older ones.
 */
object ProcessingCheck {

    private const val MAX_AGE_SECONDS = 3L * 24 * 60 * 60
    private const val MAX_PER_RUN = 10

    /** Call from an IO dispatcher. Returns how many captures were newly flagged. */
    fun run(context: Context, transport: GitHubTransport? = null): Int {
        val settings = Settings(context)
        val config = settings.config() ?: return 0
        return run(QueueStore(context), config, transport ?: settings.transport(), System.currentTimeMillis() / 1000)
    }

    fun run(store: QueueStore, config: RepoConfig, transport: GitHubTransport, now: Long): Int {
        val candidates = store.list()
            .filter { it.isSent && !it.processingFailed && now - (it.sentAt ?: it.createdAt) < MAX_AGE_SECONDS }
            .sortedWith(compareBy({ it.lastCheckedAt }, { it.createdAt }))
            .take(MAX_PER_RUN)
        var flagged = 0
        val visited = ArrayList<String>()
        for (record in candidates) {
            val reply = transport.getContents(config, "${CaptureUploader.INBOX_DIR}/${record.dirName}/ERROR.md")
            if (reply is Reply.SignInRefused) break
            if (reply is Reply.Http && (reply.code == 401 || reply.code == 403)) {
                Log.w(LOG_TAG, "processing check stopped: HTTP ${reply.code}")
                break
            }
            visited += record.key
            if (reply is Reply.Http && reply.code == 200) {
                store.markProcessingFailed(record.key)
                flagged++
            }
        }
        store.markProcessingChecked(visited, now)
        return flagged
    }
}
