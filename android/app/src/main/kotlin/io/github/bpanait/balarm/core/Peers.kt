package io.github.bpanait.balarm.core

/** Someone this phone is paired with. [pairingId] is null only for M0 admin-made links. */
data class Peer(val id: String, val name: String, val pairingId: String?)

/**
 * The server's pairing list decides who is paired; the user's local "Unpair" wins at once,
 * even before the server has heard about it (offline, or a retry still pending).
 */
object PeerRules {
    fun authorizedSenders(peers: List<Peer>, unpairing: Set<String>): Set<String> =
        peers.filter { it.pairingId == null || it.pairingId !in unpairing }.map { it.id }.toSet()

    /**
     * Applies a fresh server list. Returns the peers to keep and the unpairs still pending: an
     * unpair is finished once the server no longer lists that pairing.
     */
    fun reconcile(serverPeers: List<Peer>, unpairing: Set<String>): Pair<List<Peer>, Set<String>> {
        val listed = serverPeers.mapNotNull { it.pairingId }.toSet()
        return serverPeers to unpairing.intersect(listed)
    }
}
