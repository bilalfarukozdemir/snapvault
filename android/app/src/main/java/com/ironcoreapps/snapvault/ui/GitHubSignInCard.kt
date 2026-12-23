package com.ironcoreapps.snapvault.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ironcoreapps.snapvault.R
import com.ironcoreapps.snapvault.RepoListState
import com.ironcoreapps.snapvault.SignInModel
import com.ironcoreapps.snapvault.core.DeviceFlow
import com.ironcoreapps.snapvault.core.RepoAccess
import com.ironcoreapps.snapvault.core.RepoChoice
import com.ironcoreapps.snapvault.core.SignInState
import com.ironcoreapps.snapvault.data.CredentialStatus
import com.ironcoreapps.snapvault.data.GitHubApp

/**
 * "Sign in with GitHub": the button, the code to type on GitHub, waiting/cancel, the repository list
 * and sign-out. The flow itself runs in [SignInModel], so a trip to the browser or a rotation does not
 * stop it. Only shown when the build has a GitHub App client id.
 */
@Composable
fun GitHubSignInCard(
    model: SignInModel,
    openPage: (url: String, noBrowser: Int) -> Unit,
    picked: (RepoChoice) -> Unit,
) {
    if (!GitHubApp.enabled) return
    val context = LocalContext.current
    var showRepos by rememberSaveable { mutableStateOf(false) }
    val status = model.status

    // Settings restored after a process kill: the list was not read by opening the screen.
    LaunchedEffect(status) {
        if (model.repos == RepoListState.None) model.loadRepos()
    }

    Surface(color = Palette.card, shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            when (val state = model.state) {
                SignInState.Starting -> {
                    Text(stringResource(R.string.signin_title), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(R.string.signin_starting), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(onClick = model::cancel, modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(R.string.action_cancel))
                    }
                }
                is SignInState.Waiting -> WaitingBlock(state, model, openPage, context)
                else -> {
                    if (state is SignInState.Failed) {
                        Text(failureText(state), color = Palette.red, style = MaterialTheme.typography.bodySmall)
                    }
                    SignedBlock(model, status, openPage) { showRepos = true }
                }
            }
        }
    }

    if (showRepos) {
        RepoDialog(model.repos, onDismiss = { showRepos = false }, onRefresh = model::loadRepos) {
            showRepos = false
            picked(it)
        }
    }
}

@Composable
private fun WaitingBlock(
    state: SignInState.Waiting,
    model: SignInModel,
    openPage: (String, Int) -> Unit,
    context: Context,
) {
    Text(stringResource(R.string.signin_code_title), style = MaterialTheme.typography.titleSmall)
    Text(
        state.userCode,
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.Bold,
        fontSize = 28.sp,
        color = Palette.accent,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        OutlinedButton(
            onClick = {
                val clipboard = context.getSystemService(ClipboardManager::class.java)
                clipboard?.setPrimaryClip(ClipData.newPlainText("GitHub", state.userCode))
                Toast.makeText(context, R.string.signin_copied, Toast.LENGTH_SHORT).show()
            },
            modifier = Modifier.weight(1f),
        ) { Text(stringResource(R.string.signin_copy)) }
        Button(
            onClick = { openPage(state.verificationUri, R.string.signin_no_browser) },
            modifier = Modifier.weight(1f),
        ) { Text(stringResource(R.string.signin_open)) }
    }
    Text(stringResource(R.string.signin_waiting), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
    TextButton(onClick = model::cancel) { Text(stringResource(R.string.action_cancel)) }
}

@Composable
private fun SignedBlock(
    model: SignInModel,
    status: CredentialStatus,
    openPage: (String, Int) -> Unit,
    chooseRepository: () -> Unit,
) {
    when (status) {
        CredentialStatus.GITHUB, CredentialStatus.GITHUB_WAITING -> {
            val access = model.access
            Text(stringResource(R.string.signed_in_title), style = MaterialTheme.typography.titleSmall)
            Text(stringResource(R.string.signed_in_body), color = Palette.muted, style = MaterialTheme.typography.bodySmall)
            if (model.savedRepository.isNotBlank()) {
                Text(model.savedRepository, style = MaterialTheme.typography.bodyMedium)
            }
            RepoStatus(model.repos)
            val warning = when {
                access == RepoAccess.MISSING && status == CredentialStatus.GITHUB_WAITING ->
                    stringResource(R.string.repo_no_access_token_kept, model.savedRepository)
                access == RepoAccess.MISSING -> stringResource(R.string.repo_no_access, model.savedRepository)
                // It reaches the repository but could not take over from the pasted token: the write failed.
                access == RepoAccess.GRANTED && status == CredentialStatus.GITHUB_WAITING ->
                    stringResource(R.string.signin_err_not_stored)
                else -> null
            }
            if (warning != null) Text(warning, color = Palette.red, style = MaterialTheme.typography.bodySmall)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(
                    onClick = chooseRepository,
                    enabled = model.repos is RepoListState.Found,
                    modifier = Modifier.weight(1f),
                ) { Text(stringResource(R.string.repo_pick)) }
                GitHubApp.installUrl?.let { url ->
                    OutlinedButton(
                        onClick = {
                            model.installStarted()
                            openPage(url, R.string.install_no_browser)
                        },
                        modifier = Modifier.weight(1f),
                    ) { Text(stringResource(R.string.repo_install)) }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                TextButton(onClick = model::signOut) { Text(stringResource(R.string.signout)) }
                TextButton(onClick = model::loadRepos, enabled = model.repos != RepoListState.Loading) {
                    Text(stringResource(R.string.repo_refresh))
                }
            }
        }
        CredentialStatus.GITHUB_LOGIN_REQUIRED -> {
            Text(stringResource(R.string.signin_title), style = MaterialTheme.typography.titleSmall)
            Text(stringResource(R.string.signed_in_expired), color = Palette.red, style = MaterialTheme.typography.bodySmall)
            Button(onClick = model::signIn, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.signin_button)) }
            TextButton(onClick = model::signOut) { Text(stringResource(R.string.signout)) }
        }
        CredentialStatus.NONE, CredentialStatus.MANUAL -> {
            Text(stringResource(R.string.signin_title), style = MaterialTheme.typography.titleSmall)
            Text(
                stringResource(if (status == CredentialStatus.MANUAL) R.string.signin_hint_manual else R.string.signin_hint),
                color = Palette.muted,
                style = MaterialTheme.typography.bodySmall,
            )
            Button(onClick = model::signIn, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.signin_button)) }
        }
    }
}

@Composable
private fun RepoStatus(repos: RepoListState) {
    val context = LocalContext.current
    val (text, error) = when (repos) {
        RepoListState.None -> return
        RepoListState.Loading -> stringResource(R.string.repo_loading) to false
        is RepoListState.Found -> return
        RepoListState.NoInstallation -> stringResource(R.string.repo_none_installed) to false
        RepoListState.NoRepositories -> stringResource(R.string.repo_none_repos) to false
        is RepoListState.Failed -> stringResource(R.string.repo_list_failed, failureMessage(context, repos.kind, repos.detail)) to true
    }
    Text(text, color = if (error) Palette.red else Palette.muted, style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun RepoDialog(
    repos: RepoListState,
    onDismiss: () -> Unit,
    onRefresh: () -> Unit,
    onPick: (RepoChoice) -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.repo_pick_title)) },
        text = {
            val list = (repos as? RepoListState.Found)?.repos.orEmpty()
            RepoStatus(repos) // refreshing from here can take a while, fail or find nothing
            LazyColumn(Modifier.heightIn(max = 360.dp)) {
                items(list, key = { it.fullName }) { repo ->
                    TextButton(onClick = { onPick(repo) }, modifier = Modifier.fillMaxWidth()) {
                        Text(repo.fullName, modifier = Modifier.fillMaxWidth())
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onRefresh) { Text(stringResource(R.string.repo_refresh)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_back)) } },
    )
}

@Composable
private fun failureText(state: SignInState.Failed): String = when (state.problem) {
    DeviceFlow.Problem.FLOW_DISABLED -> stringResource(R.string.signin_err_disabled)
    DeviceFlow.Problem.DENIED -> stringResource(R.string.signin_err_denied)
    DeviceFlow.Problem.EXPIRED -> stringResource(R.string.signin_err_expired)
    DeviceFlow.Problem.NETWORK -> stringResource(R.string.signin_err_network, state.detail)
    DeviceFlow.Problem.REJECTED -> stringResource(R.string.signin_err_rejected, state.detail)
    DeviceFlow.Problem.NOT_STORED -> stringResource(R.string.signin_err_not_stored)
}
