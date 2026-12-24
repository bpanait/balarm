package io.github.bpanait.balarm.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class InviteLinksTest {
    private val code = "AbCdEf0123456789_-xyzABC"

    @Test fun roundTripsTheAppLink() {
        val link = InviteLinks.appLink("https://balarm.example.com/", code)
        assertEquals("balarm://pair?server=https%3A%2F%2Fbalarm.example.com&code=$code", link)
        assertEquals(InviteLink("https://balarm.example.com", code), InviteLinks.parse(link))
    }

    @Test fun pageLinkCarriesTheSameQueryInTheFragment() {
        val page = InviteLinks.pageLink("https://balarm.example.com", code)!!
        assertEquals("https://balarm.example.com/pair#server=https%3A%2F%2Fbalarm.example.com&code=$code", page)
        assertEquals(page.substringAfter('#'), InviteLinks.appLink("https://balarm.example.com", code).substringAfter('?'))
        assertEquals(page, InviteLinks.shareable("https://balarm.example.com", code))
    }

    @Test fun localTestServerSharesTheAppLink() {
        assertNull(InviteLinks.pageLink("http://127.0.0.1:8000", code))
        assertEquals(InviteLinks.appLink("http://127.0.0.1:8000", code), InviteLinks.shareable("http://127.0.0.1:8000", code))
        assertEquals("http://127.0.0.1:8000", InviteLinks.parse(InviteLinks.appLink("http://127.0.0.1:8000", code))!!.serverUrl)
    }

    @Test fun matchesTheServersLinkFormat() {
        // As printed by `balarm-admin invite` (Python's urlencode).
        val fromServer = "balarm://pair?server=https%3A%2F%2Fbalarm.example.com&code=$code"
        assertEquals(InviteLink("https://balarm.example.com", code), InviteLinks.parse(fromServer))
    }

    @Test fun rejectsBadLinks() {
        val bad = listOf(
            "balarm://enroll?server=https%3A%2F%2Fa.example&code=$code", // wrong host
            "https://a.example/pair#server=https%3A%2F%2Fa.example&code=$code", // page link, not app link
            "balarm://pair?server=http%3A%2F%2Fa.example&code=$code", // plain http to a real host
            "balarm://pair?server=https%3A%2F%2Fa.example&code=short",
            "balarm://pair?server=https%3A%2F%2Fa.example&code=has%20space%20in%20it%2012345",
            "balarm://pair?code=$code",
            "balarm://pair?server=https%3A%2F%2Fa.example",
            "balarm://pair?server=https%3A%2F%2Fa.example&code=$code&code=${code}2", // ambiguous
            "balarm://pair?server=https%3A%2F%2Fuser%40a.example&code=$code",
            "not a link",
        )
        for (link in bad) assertNull(link, InviteLinks.parse(link))
    }
}

class PeerRulesTest {
    private val alex = Peer("alex", "Alex", "pr-1")
    private val sam = Peer("sam", "Sam", "pr-2")

    @Test fun pairedPeersMayRing() {
        assertEquals(setOf("alex", "sam"), PeerRules.authorizedSenders(listOf(alex, sam), emptySet()))
    }

    @Test fun localUnpairWinsBeforeTheServerKnows() {
        assertEquals(setOf("sam"), PeerRules.authorizedSenders(listOf(alex, sam), setOf("pr-1")))
    }

    @Test fun adminLinkPeersWithoutPairingIdStillCount() {
        assertEquals(setOf("old"), PeerRules.authorizedSenders(listOf(Peer("old", "old", null)), setOf("pr-1")))
    }

    @Test fun pendingUnpairStaysUntilServerDropsThePairing() {
        val (peers, pending) = PeerRules.reconcile(listOf(alex, sam), setOf("pr-1"))
        assertEquals(listOf(alex, sam), peers)
        assertEquals(setOf("pr-1"), pending)
        assertEquals(setOf("sam"), PeerRules.authorizedSenders(peers, pending))
    }

    @Test fun serverDroppingThePairingFinishesTheUnpair() {
        val (peers, pending) = PeerRules.reconcile(listOf(sam), setOf("pr-1"))
        assertEquals(listOf(sam), peers)
        assertEquals(emptySet<String>(), pending)
    }

    @Test fun rePairingGetsANewPairingThatIsNotBlocked() {
        val again = Peer("alex", "Alex", "pr-3")
        val (peers, pending) = PeerRules.reconcile(listOf(again), setOf("pr-1"))
        assertEquals(setOf("alex"), PeerRules.authorizedSenders(peers, pending))
    }
}
