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
 * Admin provisioning (M0 and the E2E suite). People use one-time invitations instead ([InviteLinks]),
 * which carry no long-lived secret.
 */
object EnrollmentLinkParser {
    private val ID = Regex("^[a-z0-9][a-z0-9-]{1,62}$")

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

        val server = ServerUrl.normalize(params["server"]) ?: return null

        val device = params["device"]?.takeIf { ID.matches(it) } ?: return null
        val secret = params["secret"]?.takeIf { it.length >= 20 && !it.contains('.') } ?: return null
        val peers = params["peers"].orEmpty().split(",").map { it.trim() }.filter { it.isNotEmpty() }
        if (peers.any { !ID.matches(it) } || device in peers) return null
        return EnrollmentLink(server, device, secret, peers.toSet())
    }

    private fun decode(s: String): String = URLDecoder.decode(s, StandardCharsets.UTF_8)
}
