package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.BuildConfig
import com.ironcoreapps.snapvault.core.GitHubAppLinks

/**
 * The GitHub App behind "Sign in with GitHub". Both values come from `app/build.gradle.kts`
 * (`-Psnapvault.githubClientId` / `-Psnapvault.githubAppSlug`) and are public identifiers: the device
 * flow needs no client secret, and none belongs in this code. While the client id is empty the sign-in
 * button is hidden and only the pasted token is offered.
 */
object GitHubApp {
    val clientId: String get() = BuildConfig.GITHUB_CLIENT_ID
    val slug: String get() = BuildConfig.GITHUB_APP_SLUG

    val enabled: Boolean get() = clientId.isNotBlank()

    /** Where the app is installed or its repositories are changed; null without a slug. */
    val installUrl: String? get() = GitHubAppLinks.installUrl(slug)
}
