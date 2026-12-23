package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.CredentialKind
import com.ironcoreapps.snapvault.core.CredentialStore
import com.ironcoreapps.snapvault.core.Credentials
import com.ironcoreapps.snapvault.core.Json
import java.util.Base64

/**
 * The credential record: kind, access token, refresh token, expiry and the "sign in again" flag in one
 * JSON document, encrypted like [TokenVault] (AES-GCM through [SecretCipher]) and written with a single
 * atomic [KeyValueStore.commit]. Only ciphertext reaches the store.
 *
 * A token saved by an older app lives under the legacy `token_v1` key; it is read as a
 * [CredentialKind.MANUAL] record until the next save replaces it (the same commit removes the old key).
 */
class CredentialVault(private val store: KeyValueStore, private val cipher: SecretCipher) : CredentialStore {

    override fun load(): Credentials? {
        val stored = store.getString(KEY)
        if (stored != null) return decode(stored) // an unreadable v2 record is "nothing", never the older token
        val legacy = TokenVault(store, cipher).load() ?: return null
        return Credentials(CredentialKind.MANUAL, legacy)
    }

    override fun save(credentials: Credentials): Boolean {
        if (credentials.access.isBlank()) {
            clear()
            return true
        }
        val sealed = runCatching { cipher.encrypt(Json.stringify(encode(credentials)).toByteArray(Charsets.UTF_8)) }
            .getOrNull() ?: return false
        return store.commit(mapOf(KEY to Base64.getEncoder().encodeToString(sealed)), listOf(TokenVault.KEY))
    }

    /** A pasted token; blank clears everything, like the old [TokenVault.save]. */
    fun saveManual(token: String): Boolean {
        val clean = token.trim()
        if (clean.isEmpty()) {
            clear()
            return true
        }
        return save(Credentials(CredentialKind.MANUAL, clean))
    }

    override fun clear() {
        store.commit(emptyMap(), listOf(KEY, TokenVault.KEY))
    }

    private fun encode(c: Credentials): Map<String, Any?> = linkedMapOf(
        "v" to 1L,
        "kind" to c.kind.name.lowercase(),
        "access" to c.access,
        "refresh" to c.refresh,
        "expires_at" to c.expiresAt,
        "needs_login" to c.needsLogin,
    )

    private fun decode(stored: String): Credentials? = runCatching {
        val json = String(cipher.decrypt(Base64.getDecoder().decode(stored)), Charsets.UTF_8)

        @Suppress("UNCHECKED_CAST")
        val map = Json.parse(json) as Map<String, Any?>
        val kind = if (map["kind"] == "github") CredentialKind.GITHUB else CredentialKind.MANUAL
        Credentials(
            kind = kind,
            access = (map["access"] as String).takeIf { it.isNotEmpty() }!!,
            refresh = (map["refresh"] as? String)?.takeIf { it.isNotEmpty() },
            expiresAt = (map["expires_at"] as? Number)?.toLong(),
            needsLogin = map["needs_login"] == true,
        )
    }.getOrNull()

    companion object {
        const val KEY = "credentials_v2"
    }
}
