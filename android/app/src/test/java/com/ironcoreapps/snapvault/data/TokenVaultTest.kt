package com.ironcoreapps.snapvault.data

import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Same blob layout and algorithm as `KeystoreCipher`, but with an in-memory key (the Keystore needs a device). */
internal class AesGcmTestCipher(private val key: SecretKey = newKey()) : SecretCipher {
    override fun encrypt(plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key)
        return byteArrayOf(cipher.iv.size.toByte()) + cipher.iv + cipher.doFinal(plain)
    }

    override fun decrypt(blob: ByteArray): ByteArray {
        val ivLength = blob[0].toInt() and 0xFF
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob.copyOfRange(1, 1 + ivLength)))
        return cipher.doFinal(blob, 1 + ivLength, blob.size - 1 - ivLength)
    }

    companion object {
        fun newKey(): SecretKey = KeyGenerator.getInstance("AES").apply { init(256, SecureRandom()) }.generateKey()
    }
}

internal class MapStore : KeyValueStore {
    val values = linkedMapOf<String, String>()
    override fun getString(key: String) = values[key]
    override fun putString(key: String, value: String) { values[key] = value }
    override fun remove(key: String) { values.remove(key) }

    /** Every change that reached the store, one entry per commit (for ordering and atomicity checks). */
    val commits = mutableListOf<Pair<Set<String>, Set<String>>>()
    var failCommits = 0

    override fun commit(puts: Map<String, String>, removes: Collection<String>): Boolean {
        if (failCommits > 0) { failCommits--; return false }
        removes.forEach { values.remove(it) }
        values.putAll(puts)
        commits += puts.keys.toSet() to removes.toSet()
        return true
    }
}

class TokenVaultTest {

    private val token = "github_pat_11ABCDEFG0123456789_secretSecretSecret"
    private val store = MapStore()
    private val vault = TokenVault(store, AesGcmTestCipher())

    @Test
    fun roundTrip() {
        vault.save(token)
        assertEquals(token, vault.load())
        assertTrue(vault.hasToken())
    }

    @Test
    fun noPlaintextReachesTheStore() {
        vault.save(token)
        assertEquals(1, store.values.size)
        for ((key, value) in store.values) {
            assertFalse("key leaks the token: $key", key.contains(token))
            assertFalse("value leaks the token", value.contains(token))
            assertFalse("value is just Base64 of the token", value == Base64.getEncoder().encodeToString(token.toByteArray()))
            // Not even a fragment of the secret in either raw or decoded form.
            val decoded = String(Base64.getDecoder().decode(value), Charsets.ISO_8859_1)
            assertFalse(decoded.contains("secretSecret"))
            assertFalse(decoded.contains("github_pat"))
        }
    }

    @Test
    fun everyEncryptionUsesAFreshIv() {
        vault.save(token)
        val first = store.values.values.single()
        vault.save(token)
        assertNotEquals(first, store.values.values.single())
    }

    @Test
    fun theTokenIsTrimmed() {
        vault.save("  $token\n")
        assertEquals(token, vault.load())
    }

    @Test
    fun savingABlankTokenClearsIt() {
        vault.save(token)
        vault.save("   ")
        assertNull(vault.load())
        assertTrue(store.values.isEmpty())
    }

    @Test
    fun nothingStoredMeansNoToken() {
        assertNull(vault.load())
        assertFalse(vault.hasToken())
    }

    @Test
    fun aTamperedBlobIsRejectedNotReturnedAsGarbage() {
        vault.save(token)
        val raw = Base64.getDecoder().decode(store.values.values.single())
        raw[raw.size - 1] = (raw[raw.size - 1].toInt() xor 1).toByte()
        store.values["token_v1"] = Base64.getEncoder().encodeToString(raw)
        assertNull(vault.load())
    }

    @Test
    fun garbageInTheStoreIsHandled() {
        store.values["token_v1"] = "not base64 !!!"
        assertNull(vault.load())
        store.values["token_v1"] = Base64.getEncoder().encodeToString(byteArrayOf(1, 2, 3))
        assertNull(vault.load())
    }

    @Test
    fun aVaultWithADifferentKeyCannotReadIt() {
        vault.save(token)
        val other = TokenVault(store, AesGcmTestCipher())
        assertNull("a lost or replaced Keystore key must yield 'no token', not a crash", other.load())
    }

    @Test
    fun clearRemovesIt() {
        vault.save(token)
        vault.clear()
        assertNull(vault.load())
    }
}
