package com.ironcoreapps.snapvault.core

/** Where the stored access token came from. */
enum class CredentialKind {
    /** A token the user pasted (fine-grained PAT). Never refreshed, never retried on 401. */
    MANUAL,

    /** A user access token from "Sign in with GitHub" (GitHub App, device flow). Expires and is refreshed. */
    GITHUB,
}

/**
 * Everything the app knows about how to authenticate, kept together so that it is written (and read)
 * as one record. Times are epoch seconds.
 *
 * [expiresAt] and [refresh] are null for a pasted token and for a GitHub App that does not expire
 * its user tokens. [needsLogin] is set when GitHub definitively refused the refresh token: the record
 * stays so that the UI can say "sign in again", but it is never used for a request.
 */
data class Credentials(
    val kind: CredentialKind,
    val access: String,
    val refresh: String? = null,
    val expiresAt: Long? = null,
    val needsLogin: Boolean = false,
) {
    /** Tokens must never end up in a log line, an error text or a crash report. */
    override fun toString(): String =
        "Credentials(kind=$kind, access=<redacted>, refresh=${if (refresh == null) "none" else "<redacted>"}, " +
            "expiresAt=$expiresAt, needsLogin=$needsLogin)"
}

/** Durable home of the [Credentials]. The production implementation is Keystore-encrypted. */
interface CredentialStore {
    /** The record, or null when none is stored or it cannot be decrypted any more. */
    fun load(): Credentials?

    /** Replaces the record in one atomic write; false when the write did not go through. */
    fun save(credentials: Credentials): Boolean

    /** Removes the record (and any legacy token). */
    fun clear()
}
