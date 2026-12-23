package com.ironcoreapps.snapvault.data

import java.util.Base64

/** Encrypts and decrypts small secrets. The production implementation uses the Android Keystore. */
interface SecretCipher {
    fun encrypt(plain: ByteArray): ByteArray

    /** Throws if [blob] is corrupt, was tampered with, or the key is gone. */
    fun decrypt(blob: ByteArray): ByteArray
}

/** Minimal key-value storage; backed by SharedPreferences in the app, a map in tests. */
interface KeyValueStore {
    fun getString(key: String): String?
    fun putString(key: String, value: String)
    fun remove(key: String)

    /** Writes [puts] and removes [removes] as one atomic change, durable when it returns true. */
    fun commit(puts: Map<String, String>, removes: Collection<String>): Boolean
}

/**
 * Keeps the GitHub token encrypted at rest. Only ciphertext (Base64) reaches the store; the
 * plaintext token exists in memory only while a request is being built.
 *
 * This is the format of app versions before "Sign in with GitHub". It is still read (by
 * [CredentialVault]) so that a token saved earlier keeps working; new saves go to the credential record.
 */
class TokenVault(private val store: KeyValueStore, private val cipher: SecretCipher) {

    fun save(token: String) {
        val clean = token.trim()
        if (clean.isEmpty()) {
            clear()
            return
        }
        val sealed = cipher.encrypt(clean.toByteArray(Charsets.UTF_8))
        store.putString(KEY, Base64.getEncoder().encodeToString(sealed))
    }

    /** The token, or null when none is stored or it cannot be decrypted any more. */
    fun load(): String? {
        val stored = store.getString(KEY) ?: return null
        return runCatching {
            String(cipher.decrypt(Base64.getDecoder().decode(stored)), Charsets.UTF_8)
        }.getOrNull()?.takeIf { it.isNotEmpty() }
    }

    fun hasToken(): Boolean = load() != null

    fun clear() = store.remove(KEY)

    companion object {
        const val KEY = "token_v1"
    }
}
