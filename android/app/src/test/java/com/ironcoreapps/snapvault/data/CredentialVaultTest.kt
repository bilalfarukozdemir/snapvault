package com.ironcoreapps.snapvault.data

import com.ironcoreapps.snapvault.core.CredentialKind
import com.ironcoreapps.snapvault.core.Credentials
import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CredentialVaultTest {

    private val store = MapStore()
    private val cipher = AesGcmTestCipher()
    private val vault = CredentialVault(store, cipher)

    private val login = Credentials(
        CredentialKind.GITHUB,
        "ghu_ACCESSSECRET0123456789abcdef",
        "ghr_REFRESHSECRET0123456789abcdef",
        1_800_000_000L,
    )

    @Test
    fun aGithubLoginRoundTripsWithEveryField() {
        assertTrue(vault.save(login))
        assertEquals(login, vault.load())
        val dead = login.copy(needsLogin = true)
        vault.save(dead)
        assertEquals(dead, vault.load())
    }

    @Test
    fun aPastedTokenHasNoRefreshOrExpiry() {
        vault.saveManual("  github_pat_11ABC0123456789  ")
        assertEquals(Credentials(CredentialKind.MANUAL, "github_pat_11ABC0123456789"), vault.load())
    }

    @Test
    fun aTokenSavedByAnOlderAppStillWorksAsAPastedToken() {
        TokenVault(store, cipher).save("github_pat_legacy0123456789") // the old format and key
        assertEquals(Credentials(CredentialKind.MANUAL, "github_pat_legacy0123456789"), vault.load())
    }

    @Test
    fun theFirstSaveReplacesTheLegacyKeyInTheSameCommit() {
        TokenVault(store, cipher).save("github_pat_legacy0123456789")
        vault.save(login)
        assertEquals(setOf(CredentialVault.KEY), store.values.keys)
        // One write put the new record and removed the old key: no moment with both, none with neither.
        assertEquals(setOf(CredentialVault.KEY) to setOf(TokenVault.KEY), store.commits.last())
        assertEquals(1, store.commits.size)
    }

    @Test
    fun aSaveIsOneAtomicCommitAndNothingElseIsWritten() {
        vault.save(login)
        vault.save(login.copy(access = "ghu_SECONDACCESS0123456789abcdef"))
        assertEquals(2, store.commits.size)
        assertEquals(setOf(CredentialVault.KEY), store.values.keys)
    }

    @Test
    fun aFailedCommitReportsFalseAndLeavesTheOldRecord() {
        vault.save(login)
        store.failCommits = 1
        assertFalse(vault.save(login.copy(access = "ghu_NEVERSTORED0123456789abcdef")))
        assertEquals(login, vault.load())
    }

    @Test
    fun noPlaintextOfAnyFieldReachesTheStore() {
        vault.save(login)
        for ((key, value) in store.values) {
            val raw = String(Base64.getDecoder().decode(value), Charsets.ISO_8859_1)
            for (secret in listOf("ACCESSSECRET", "REFRESHSECRET", "ghu_", "ghr_", "refresh", "access", "github")) {
                assertFalse("$secret in key $key", key.contains(secret))
                assertFalse("$secret in value", value.contains(secret))
                assertFalse("$secret in decoded value", raw.contains(secret))
            }
        }
    }

    @Test
    fun anUnreadableRecordIsNothingAndNeverFallsBackToTheOldToken() {
        TokenVault(store, cipher).save("github_pat_legacy0123456789")
        store.values[CredentialVault.KEY] = "garbage !!!"
        assertNull(vault.load())

        vault.save(login)
        val raw = Base64.getDecoder().decode(store.values.getValue(CredentialVault.KEY))
        raw[raw.size - 1] = (raw[raw.size - 1].toInt() xor 1).toByte()
        store.values[CredentialVault.KEY] = Base64.getEncoder().encodeToString(raw)
        assertNull("a tampered record is rejected", vault.load())
        assertNull("another Keystore key cannot read it", CredentialVault(store, AesGcmTestCipher()).load())
    }

    @Test
    fun clearRemovesTheRecordAndTheLegacyToken() {
        TokenVault(store, cipher).save("github_pat_legacy0123456789")
        vault.save(login)
        vault.clear()
        assertNull(vault.load())
        assertTrue(store.values.isEmpty())

        TokenVault(store, cipher).save("github_pat_legacy0123456789")
        vault.clear()
        assertTrue(store.values.isEmpty())
    }

    @Test
    fun savingABlankPastedTokenClearsTheLogin() {
        vault.save(login)
        vault.saveManual("   ")
        assertNull(vault.load())
    }

    @Test
    fun aPastedTokenReplacesAGithubLogin() {
        vault.save(login)
        vault.saveManual("github_pat_replaces0123456789")
        assertEquals(CredentialKind.MANUAL, vault.load()?.kind)
        assertNull(vault.load()?.refresh)
    }

    @Test
    fun credentialsToStringHidesTheTokens() {
        val text = login.toString()
        assertFalse(text.contains("ACCESSSECRET"))
        assertFalse(text.contains("REFRESHSECRET"))
    }
}
