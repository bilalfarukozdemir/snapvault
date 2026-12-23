package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.CredentialKind
import com.ironcoreapps.snapvault.core.CredentialStore
import com.ironcoreapps.snapvault.core.Credentials
import com.ironcoreapps.snapvault.core.Json
import com.ironcoreapps.snapvault.core.Replaced
import java.util.Base64

/**
 * The credential record: kind, access token, refresh token, expiry and the "sign in again" flag in one
 * JSON document, encrypted like [TokenVault] (AES-GCM through [SecretCipher]) and written with a single
 * atomic [KeyValueStore.commit]. Only ciphertext reaches the store.
 *
 * A token saved by an older app lives under the legacy `token_v1` key; it is read as a
 * [CredentialKind.MANUAL] record until the next save replaces it (the same commit removes the old key).
 *
 * A GitHub login can also wait next to a pasted token ([saveLogin]): the token stays in use until the
 * login is seen to reach the chosen repository, then [promote] lets the login take over.
 *
 * One short lock for the whole process guards every instance (each `Settings` builds its own), so a
 * read-check-write is one step. It is never held during a network request.
 */
class CredentialVault(private val store: KeyValueStore, private val cipher: SecretCipher) : CredentialStore {

    /** The GitHub login wherever it is stored, waiting or in use: for the requests made as the user. */
    val logins: CredentialStore = object : CredentialStore by this@CredentialVault {
        override fun load(): Credentials? = synchronized(LOCK) {
            loadPending() ?: this@CredentialVault.load()?.takeIf { it.kind == CredentialKind.GITHUB }
        }
    }

    override fun load(): Credentials? = synchronized(LOCK) {
        val stored = store.getString(KEY)
        if (stored != null) return decode(stored) // an unreadable v2 record is "nothing", never the older token
        val legacy = TokenVault(store, cipher).load() ?: return null
        return Credentials(CredentialKind.MANUAL, legacy)
    }

    /** The login that waits for access to the repository, or null. */
    fun loadPending(): Credentials? = synchronized(LOCK) { store.getString(PENDING_KEY)?.let(::decode) }

    override fun save(credentials: Credentials): Boolean = synchronized(LOCK) {
        if (credentials.access.isBlank()) {
            clear()
            return true
        }
        val sealed = seal(credentials) ?: return false
        return store.commit(mapOf(KEY to sealed), replacedKeys())
    }

    override fun replaceIf(old: Credentials, new: Credentials): Replaced = synchronized(LOCK) {
        // A login may have been promoted while it was being renewed: it is written where it lives now.
        val key = when (old) {
            loadPending() -> PENDING_KEY
            load() -> KEY
            else -> return Replaced.CHANGED
        }
        val sealed = seal(new) ?: return Replaced.NOT_WRITTEN
        val removes = if (key == KEY) listOf(TokenVault.KEY) else emptyList()
        // Tried twice: a renewed login that is not written is lost (its refresh token works only once).
        val written = store.commit(mapOf(key to sealed), removes) || store.commit(mapOf(key to sealed), removes)
        return if (written) Replaced.DONE else Replaced.NOT_WRITTEN
    }

    /**
     * Stores a finished sign-in. With [keepManual] a pasted token stays in use and the login waits beside
     * it until [promote]; otherwise the login replaces whatever is stored.
     */
    fun saveLogin(login: Credentials, keepManual: Boolean): Boolean = synchronized(LOCK) {
        if (!keepManual || load()?.kind != CredentialKind.MANUAL) return save(login)
        val sealed = seal(login) ?: return false
        return store.commit(mapOf(PENDING_KEY to sealed), emptyList())
    }

    /** The waiting login replaces the pasted token, in one commit. True when none is waiting any more. */
    fun promote(): Boolean = synchronized(LOCK) {
        val sealed = store.getString(PENDING_KEY) ?: return true
        val login = decode(sealed) ?: return false
        if (login.needsLogin) return false
        return store.commit(mapOf(KEY to sealed), listOf(PENDING_KEY, TokenVault.KEY))
    }

    /** Forgets the GitHub login, waiting or in use. A pasted token stays. */
    fun signOut(): Unit = synchronized(LOCK) {
        if (load()?.kind == CredentialKind.MANUAL) store.commit(emptyMap(), listOf(PENDING_KEY)) else clear()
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

    override fun clear(): Unit = synchronized(LOCK) {
        store.commit(emptyMap(), listOf(KEY) + replacedKeys())
    }

    /** What a new record in [KEY] makes obsolete. */
    private fun replacedKeys(): List<String> =
        listOfNotNull(TokenVault.KEY, PENDING_KEY.takeIf { store.getString(it) != null })

    private fun seal(c: Credentials): String? = runCatching {
        Base64.getEncoder().encodeToString(cipher.encrypt(Json.stringify(encode(c)).toByteArray(Charsets.UTF_8)))
    }.getOrNull()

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

        /** Same format as [KEY]: a GitHub login that does not reach the chosen repository yet. */
        const val PENDING_KEY = "credentials_pending_v2"

        private val LOCK = Any()
    }
}
