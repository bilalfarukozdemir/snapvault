package com.ironcoreapps.snapvault.core

import java.io.File
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Sign-in secrets (access, refresh, device code, form bodies) must not reach `Log` or the UI texts. */
class TokenLogPrivacyTest {

    private fun mainSources(): List<File> {
        val root = listOf(File("src/main/java"), File("app/src/main/java")).first { it.isDirectory }
        return root.walkTopDown().filter { it.isFile && it.extension == "kt" }.toList()
    }

    private fun logCalls(text: String): List<String> {
        val calls = ArrayList<String>()
        var from = 0
        val start = Regex("""\bLog\.[vdiwe]\(""")
        while (true) {
            val m = start.find(text, from) ?: break
            var depth = 0
            var i = m.range.last
            while (i < text.length) {
                if (text[i] == '(') depth++
                if (text[i] == ')' && --depth == 0) break
                i++
            }
            calls += text.substring(m.range.first, minOf(i + 1, text.length))
            from = m.range.last + 1
        }
        return calls
    }

    @Test
    fun noLogCallMentionsASignInSecret() {
        val forbidden = Regex(
            """\$\{?(access|refresh|deviceCode|device_code|credentials|token|form|reply\.body|body)\b|\.(access|refresh|deviceCode|token)\b""",
            RegexOption.IGNORE_CASE,
        )
        var checked = 0
        for (file in mainSources()) {
            for (call in logCalls(file.readText())) {
                checked++
                assertFalse("${file.name}: ${call.take(120)}", forbidden.containsMatchIn(call))
            }
        }
        assertTrue(checked > 5)
    }

    @Test
    fun theOAuthTransportNeverLogsRequestsOrBodies() {
        val text = File(mainSources().first { it.name == "OkHttpGitHubTransport.kt" }.path).readText()
        assertFalse(text.contains("HttpLoggingInterceptor"))
        assertFalse(logCalls(text).isNotEmpty())
    }

    @Test
    fun theSecretCarryingTypesRedactTheirToString() {
        val code = DeviceCode("devicecodesecret1234567890", "AB-CD", "https://github.com/login/device", 1, 5)
        assertFalse(code.toString().contains("devicecodesecret"))
        assertFalse(Credentials(CredentialKind.GITHUB, "ghu_secretaccess0123456789", "ghr_secretrefresh0123456789", 1).toString().contains("secret"))
        assertFalse(TokenBroker.Result.Token("ghu_secretaccess0123456789", true).toString().contains("secret"))
    }
}
