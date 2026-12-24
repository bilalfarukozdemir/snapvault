package com.ironcoreapps.snapvault.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.ironcoreapps.snapvault.R
import com.ironcoreapps.snapvault.core.Format
import com.ironcoreapps.snapvault.data.QueueRecord
import com.ironcoreapps.snapvault.data.Status

/** Details of one capture — read-only; text can be selected and copied. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RecordDetailScreen(record: QueueRecord, showComputer: Boolean, back: () -> Unit) {
    BackHandler(onBack = back)
    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.detail_title)) },
                navigationIcon = {
                    IconButton(onClick = back) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.action_back))
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.background,
                    titleContentColor = MaterialTheme.colorScheme.onBackground,
                    navigationIconContentColor = MaterialTheme.colorScheme.onBackground,
                ),
            )
        },
    ) { padding ->
        Column(
            Modifier.padding(padding).fillMaxSize().verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Panel {
                StatusIndicator(record, showComputer)
                Text(
                    stringResource(
                        when (record.status) {
                            Status.PENDING -> R.string.explain_pending
                            Status.SENDING -> R.string.explain_sending
                            Status.SENT -> if (record.isDelivered) R.string.explain_delivered else R.string.explain_sent
                            Status.ERROR -> R.string.explain_error
                        },
                    ),
                    color = Palette.muted,
                    style = MaterialTheme.typography.bodySmall,
                )
                Line(stringResource(R.string.detail_id), record.captureId)
                Line(stringResource(R.string.detail_created), Format.time(record.createdAt * 1000))
                record.sentAt?.let { Line(stringResource(R.string.detail_uploaded), Format.time(it * 1000)) }
                record.deliveredAt?.let {
                    Line(stringResource(R.string.status_on_computer), "${Format.time(it * 1000)} (${record.deliveredTo})")
                }
                if (record.attempts > 1) Line(stringResource(R.string.detail_attempts), "${record.attempts}")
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
            }

            record.title?.takeIf { it.isNotBlank() }?.let { Section(stringResource(R.string.detail_section_title), it) }
            record.url?.let { Section(stringResource(R.string.detail_section_link), it) }
            record.text?.takeIf { it.isNotBlank() && it != record.url }?.let { Section(stringResource(R.string.detail_section_text), it) }
            if (record.note.isNotBlank()) Section(stringResource(R.string.detail_section_note), record.note)

            if (record.files.isNotEmpty()) {
                Panel {
                    Label(stringResource(R.string.detail_files, record.files.size))
                    record.files.forEach { file ->
                        Text(file.name, style = MaterialTheme.typography.bodyMedium)
                        val size = if (file.originalSize > file.size) {
                            "${Format.size(file.originalSize)} → ${Format.size(file.size)}"
                        } else {
                            Format.size(file.size)
                        }
                        Text("${typeLabel(file.mime)} · $size", color = Palette.muted, style = MaterialTheme.typography.bodySmall)
                        file.shrinkNote?.let { Text(it, color = Palette.muted, style = MaterialTheme.typography.bodySmall) }
                    }
                    if (record.isSent) {
                        Text(stringResource(R.string.detail_files_removed), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}

@Composable
private fun Panel(content: @Composable () -> Unit) {
    Surface(color = Palette.card, shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) { content() }
    }
}

@Composable
private fun Label(text: String) = Text(text, color = Palette.muted, style = MaterialTheme.typography.labelMedium)

@Composable
private fun Line(name: String, value: String) = Text("$name: $value", style = MaterialTheme.typography.bodySmall)

@Composable
private fun Section(name: String, text: String) = Panel {
    Label(name)
    SelectionContainer { Text(text, style = MaterialTheme.typography.bodyMedium) }
}
