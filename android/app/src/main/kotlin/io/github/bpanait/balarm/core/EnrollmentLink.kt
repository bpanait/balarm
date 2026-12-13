package io.github.bpanait.balarm.core

import java.net.URI
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

data class EnrollmentLink(
    val serverUrl: String,
    val deviceId: String,
    val secret: String,
    val peers: Set<String>,
)

/**
 * Parses balarm://enroll?server=...&device=...&secret=...&peers=a,b (from `balarm-admin create-device`).
 * M0 provisioning only; M1 replaces it with one-time pairing invitations.
 */
object EnrollmentLinkParser {
    private val ID = Regex("^[a-z0-9][a-z0-9-]{1,62}$")
    /** Plain HTTP is only accepted for local test backends; the network security config enforces the same. */
    private val LOCAL_TEST_HOSTS = setOf("10.0.2.2", "127.0.0.1", "localhost")

    fun parse(link: String): EnrollmentLink? {
        val uri = try {
            URI(link)
        } catch (e: Exception) {
            return null
        }
        if (uri.scheme != "balarm" || uri.host != "enroll") return null
        val params = (uri.rawQuery ?: return null).split("&").mapNotNull { part ->
            val i = part.indexOf('=')
            if (i <= 0) null else decode(part.substring(0, i)) to decode(part.substring(i + 1))
        }.toMap()

        val server = params["server"]?.trimEnd('/') ?: return null
        val serverUri = try {
            URI(server)
        } catch (e: Exception) {
            return null
        }
        val secure = serverUri.scheme == "https"
        val localTest = serverUri.scheme == "http" && serverUri.host in LOCAL_TEST_HOSTS
        if (!(secure || localTest) || serverUri.host.isNullOrEmpty()) return null

        val device = params["device"]?.takeIf { ID.matches(it) } ?: return null
        val secret = params["secret"]?.takeIf { it.length >= 20 && !it.contains('.') } ?: return null
        val peers = params["peers"].orEmpty().split(",").map { it.trim() }.filter { it.isNotEmpty() }
        if (peers.any { !ID.matches(it) } || device in peers) return null
        return EnrollmentLink(server, device, secret, peers.toSet())
    }

    private fun decode(s: String): String = URLDecoder.decode(s, StandardCharsets.UTF_8)
}
