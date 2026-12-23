package com.ironcoreapps.snapvault.ui

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import com.ironcoreapps.snapvault.R
import com.ironcoreapps.snapvault.data.FailureKind
import com.ironcoreapps.snapvault.data.GitHubApp

/** Localized, user-facing explanation of a [FailureKind]; [detail] is the technical specifics. */
fun failureMessage(context: Context, kind: FailureKind, detail: String?): String {
    val d = detail.orEmpty()
    return when (kind) {
        FailureKind.BAD_TOKEN ->
            context.getString(if (GitHubApp.enabled) R.string.err_bad_token_signin else R.string.err_bad_token)
        FailureKind.FORBIDDEN -> context.getString(R.string.err_forbidden)
        FailureKind.NOT_FOUND -> context.getString(R.string.err_not_found)
        FailureKind.SIGNIN_REFUSED -> context.getString(R.string.err_signin_refused, d)
        FailureKind.TOO_LARGE -> context.getString(R.string.err_too_large, d)
        FailureKind.REJECTED -> context.getString(R.string.err_rejected, d)
        FailureKind.PREPARE_FAILED -> context.getString(R.string.err_prepare_failed, d)
        FailureKind.CONTENT_MISMATCH -> context.getString(R.string.err_content_mismatch, d)
        FailureKind.NETWORK -> context.getString(R.string.err_network, d)
        FailureKind.SERVER -> context.getString(R.string.err_server, d)
        FailureKind.CONFLICT -> context.getString(R.string.err_conflict, d)
        FailureKind.RATE_LIMITED -> context.getString(R.string.err_rate_limited)
    }
}

@Composable
fun failureText(kind: FailureKind, detail: String?): String = failureMessage(LocalContext.current, kind, detail)

/** Coarse type label for a MIME type. */
@Composable
fun typeLabel(mime: String): String = stringResource(
    when {
        mime.startsWith("image/") -> R.string.type_image
        mime.startsWith("video/") -> R.string.type_video
        mime.startsWith("audio/") -> R.string.type_audio
        mime == "application/pdf" -> R.string.type_pdf
        else -> R.string.type_file
    },
)
