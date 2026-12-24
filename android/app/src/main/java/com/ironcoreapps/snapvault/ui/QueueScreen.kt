package com.ironcoreapps.snapvault.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CloudUpload
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.FilterList
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.ironcoreapps.snapvault.R
import com.ironcoreapps.snapvault.core.Format
import com.ironcoreapps.snapvault.core.ProcessingCheck
import com.ironcoreapps.snapvault.data.QueueRecord
import com.ironcoreapps.snapvault.data.Status

/**
 * Queue screen: captures wait here; uploaded ones stay as read-only history.
 * The filter button hides captures that are already in the repository.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QueueScreen(
    records: List<QueueRecord>,
    loading: Boolean,
    delete: (String) -> Unit,
    refresh: () -> Unit,
    sendNow: () -> Unit,
    openSettings: () -> Unit,
    configured: Boolean,
    retry: (String) -> Unit,
    busy: Boolean,
    newNote: () -> Unit,
    open: (String) -> Unit,
    target: String?,
) {
    var unsentOnly by rememberSaveable { mutableStateOf(false) }
    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.app_name)) },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.background,
                    titleContentColor = MaterialTheme.colorScheme.onBackground,
                ),
                actions = {
                    IconButton(onClick = { unsentOnly = !unsentOnly }) {
                        Icon(
                            Icons.Filled.FilterList,
                            contentDescription = stringResource(if (unsentOnly) R.string.filter_show_all else R.string.filter_unsent_only),
                            tint = if (unsentOnly) Palette.accent else Palette.muted,
                        )
                    }
                    IconButton(onClick = sendNow) {
                        Icon(Icons.Filled.CloudUpload, contentDescription = stringResource(R.string.action_send_now), tint = Palette.accent)
                    }
                    IconButton(onClick = openSettings) {
                        Icon(Icons.Filled.Settings, contentDescription = stringResource(R.string.action_settings), tint = Palette.muted)
                    }
                    IconButton(onClick = refresh) {
                        Icon(Icons.Filled.Refresh, contentDescription = stringResource(R.string.action_refresh), tint = Palette.muted)
                    }
                },
            )
        },
        floatingActionButton = {
            ExtendedFloatingActionButton(
                onClick = newNote,
                icon = { Icon(Icons.Filled.Edit, contentDescription = null) },
                text = { Text(stringResource(R.string.fab_note)) },
                containerColor = Palette.accent,
            )
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize().padding(horizontal = 16.dp)) {
            when {
                loading -> Text(stringResource(R.string.loading), color = Palette.muted)
                records.isEmpty() -> EmptyQueue(configured)
                else -> {
                    val sending = records.count { it.status == Status.SENDING }
                    val queued = sending + records.count { it.status == Status.PENDING }
                    val failed = records.count { it.status == Status.ERROR }
                    val inRepo = records.count { it.status == Status.SENT }
                    Text(
                        text = stringResource(R.string.summary_queued, queued) +
                            (if (failed > 0) stringResource(R.string.summary_failed, failed) else "") +
                            stringResource(R.string.summary_in_repo, inRepo),
                        color = if (failed > 0) Palette.amber else Palette.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = stringResource(
                            when {
                                !configured -> R.string.hint_not_configured
                                failed > 0 -> R.string.hint_errors
                                sending > 0 -> R.string.hint_sending
                                queued > 0 -> R.string.hint_queued
                                else -> R.string.hint_all_sent
                            },
                        ),
                        color = if (configured && failed == 0) Palette.muted else Palette.amber,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    val shown = if (unsentOnly) records.filter { it.status != Status.SENT } else records
                    if (unsentOnly) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = stringResource(R.string.filter_banner, shown.size, records.size),
                            color = Palette.accent,
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.clickable { unsentOnly = false },
                        )
                    }
                    Spacer(Modifier.height(12.dp))
                    if (shown.isEmpty()) {
                        Text(stringResource(R.string.no_unsent), color = Palette.muted, style = MaterialTheme.typography.bodyMedium)
                    }
                    val computerStep = ProcessingCheck.computerStepKeys(records, target, System.currentTimeMillis() / 1000)
                    LazyColumn(
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                        contentPadding = PaddingValues(bottom = 96.dp),
                    ) {
                        items(shown, key = { it.key }) { record ->
                            RecordCard(record, record.key in computerStep, delete, retry, busy, open)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun RecordCard(
    record: QueueRecord,
    showComputer: Boolean,
    delete: (String) -> Unit,
    retry: (String) -> Unit,
    busy: Boolean,
    open: (String) -> Unit,
) {
    Surface(
        color = Palette.card,
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier.fillMaxWidth().clickable { open(record.key) },
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = recordTitle(record),
                    style = MaterialTheme.typography.titleSmall,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                // Uploaded captures are read-only history; deleting one that is being sent would pull files from under the worker.
                if (record.status != Status.SENT && record.status != Status.SENDING) {
                    IconButton(onClick = { delete(record.key) }) {
                        Icon(Icons.Filled.Delete, contentDescription = stringResource(R.string.action_delete), tint = Palette.muted)
                    }
                }
            }
            Text(subtitle(record), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
            StatusIndicator(record, showComputer)
            if (record.note.isNotBlank()) {
                Text(stringResource(R.string.label_note, record.note), style = MaterialTheme.typography.bodySmall)
            }
            record.errorKind?.let {
                Text(failureText(it, record.errorDetail), color = Palette.red, style = MaterialTheme.typography.bodySmall)
            }
            if (record.processingFailed) {
                Text(
                    stringResource(R.string.processing_failed, record.dirName),
                    color = Palette.red,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (record.status == Status.ERROR) {
                OutlinedButton(onClick = { retry(record.key) }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                    Icon(Icons.Filled.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(R.string.action_retry))
                }
            }
        }
    }
}

@Composable
private fun EmptyQueue(configured: Boolean) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.empty_title), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.empty_body), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
            if (!configured) {
                Text(stringResource(R.string.empty_not_configured), color = Palette.amber, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
internal fun recordTitle(record: QueueRecord): String =
    record.title?.takeIf { it.isNotBlank() }
        ?: record.files.firstOrNull()?.name
        ?: Format.titleFromText(record.text)
        ?: stringResource(R.string.record_default_title)

@Composable
private fun subtitle(record: QueueRecord): String {
    val kinds = if (record.files.isEmpty()) {
        stringResource(R.string.type_text)
    } else {
        record.files.map { typeLabel(it.mime) }.distinct().joinToString("+")
    }
    val size = if (record.files.isEmpty()) "" else " · ${Format.size(record.totalBytes)}"
    return "${Format.time(record.createdAt * 1000)} · $kinds$size"
}

/**
 * Queued/Sending/Error → In repo → On computer. Reached steps are filled; the current one is bold.
 * [showComputer]: see [ProcessingCheck.computerStepKeys].
 */
@Composable
internal fun StatusIndicator(record: QueueRecord, showComputer: Boolean) {
    val step = when {
        record.isDelivered -> 2
        record.isSent -> 1
        else -> 0
    }
    val first = stringResource(
        when (record.status) {
            Status.ERROR -> R.string.status_error
            Status.SENDING -> R.string.status_sending
            else -> R.string.status_queued
        },
    )
    val labels = listOfNotNull(
        first,
        stringResource(R.string.status_in_repo),
        if (showComputer) stringResource(R.string.status_on_computer) else null,
    )
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
        labels.forEachIndexed { i, label ->
            val color = when {
                i == 0 && record.status == Status.ERROR -> Palette.red
                i > step -> Palette.muted.copy(alpha = 0.45f)
                step >= 1 -> Palette.green
                else -> Palette.amber
            }
            if (i > 0) {
                Box(
                    Modifier.weight(1f).padding(horizontal = 4.dp).height(2.dp)
                        .background(if (i <= step) color else Palette.muted.copy(alpha = 0.25f)),
                )
            }
            Box(Modifier.size(8.dp).background(color, CircleShape))
            Spacer(Modifier.width(4.dp))
            Text(
                label,
                color = color,
                style = MaterialTheme.typography.labelSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                fontWeight = if (i == step) FontWeight.Bold else FontWeight.Normal,
            )
        }
    }
}
