package io.github.bpanait.balarm.core

import java.net.URI
import java.net.URLDecoder
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

/** A one-time invitation: sets up a new phone, pairs with the inviter, or both. */
data class InviteLink(val serverUrl: String, val code: String)

object ServerUrl {
    /** Plain HTTP is only accepted for local test backends; the network security config enforces the same. */
    private val LOCAL_TEST_HOSTS = setOf("10.0.2.2", "127.0.0.1", "localhost")

    /** The URL without a trailing slash if it is https (or http to a local test host), else null. */
    fun normalize(raw: String?): String? {
        val server = raw?.trim()?.trimEnd('/') ?: return null
        val uri = try {
            URI(server)
        } catch (e: Exception) {
            return null
        }
        if (uri.host.isNullOrEmpty() || uri.rawQuery != null || uri.rawFragment != null || uri.rawUserInfo != null) return null
        val secure = uri.scheme == "https"
        val localTest = uri.scheme == "http" && uri.host in LOCAL_TEST_HOSTS
        return if (secure || localTest) server else null
    }
}

/**
 * balarm://pair?server=...&code=... (opens the app) and https://<server>/pair#server=...&code=...
 * (tappable in messaging apps and camera QR scanners; the page hands the fragment to the app, and
 * browsers never send a fragment to the server).
 */
object InviteLinks {
    private val CODE = Regex("^[A-Za-z0-9_-]{16,64}$")

    fun parse(link: String): InviteLink? {
        val uri = try {
            URI(link.trim())
        } catch (e: Exception) {
            return null
        }
        if (uri.scheme != "balarm" || uri.host != "pair") return null
        val params = queryParams(uri.rawQuery ?: return null) ?: return null
        val server = ServerUrl.normalize(params["server"]) ?: return null
        val code = params["code"]?.takeIf { CODE.matches(it) } ?: return null
        return InviteLink(server, code)
    }

    fun appLink(server: String, code: String): String = "balarm://pair?" + query(server, code)

    /** The https page link, or null for a local test server that has no such page. */
    fun pageLink(server: String, code: String): String? =
        if (server.startsWith("https://")) "${server.trimEnd('/')}/pair#" + query(server, code) else null

    /** What to share or put in a QR code. */
    fun shareable(server: String, code: String): String = pageLink(server, code) ?: appLink(server, code)

    private fun query(server: String, code: String): String =
        "server=" + encode(server.trimEnd('/')) + "&code=" + encode(code)

    private fun encode(s: String): String = URLEncoder.encode(s, StandardCharsets.UTF_8)

    /** Null if a key repeats: an ambiguous link is refused rather than guessed at. */
    internal fun queryParams(raw: String): Map<String, String>? {
        val out = mutableMapOf<String, String>()
        for (part in raw.split("&")) {
            val i = part.indexOf('=')
            if (i <= 0) continue
            val key = URLDecoder.decode(part.substring(0, i), StandardCharsets.UTF_8)
            if (out.put(key, URLDecoder.decode(part.substring(i + 1), StandardCharsets.UTF_8)) != null) return null
        }
        return out
    }
}
