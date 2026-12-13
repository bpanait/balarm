package io.github.bpanait.balarm.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class VolumePolicyTest {
    @Test fun raisesToFloor() {
        assertEquals(VolumePlan(0, 6), VolumePolicy.plan(current = 0, min = 1, max = 7, floorPercent = 80))
    }

    @Test fun neverLowers() {
        assertNull(VolumePolicy.plan(current = 7, min = 1, max = 7, floorPercent = 80))
        assertNull(VolumePolicy.plan(current = 6, min = 1, max = 7, floorPercent = 80))
    }

    @Test fun respectsStreamMinimum() {
        assertEquals(VolumePlan(0, 1), VolumePolicy.plan(current = 0, min = 1, max = 7, floorPercent = 0))
    }

    @Test fun restoresOnlyIfUnchangedByUser() {
        val plan = VolumePlan(original = 2, target = 6)
        assertTrue(VolumePolicy.shouldRestore(plan, 6))
        assertFalse(VolumePolicy.shouldRestore(plan, 4))
    }
}

class EnrollmentLinkParserTest {
    private val secret = "abcdefghijklmnopqrstuvwxyz012345_-"

    @Test fun parsesAdminLink() {
        val link = EnrollmentLinkParser.parse(
            "balarm://enroll?server=https%3A%2F%2Fbalarm.example.com%2F&device=bob-galaxy&secret=$secret&peers=alice-pixel"
        )!!
        assertEquals("https://balarm.example.com", link.serverUrl)
        assertEquals("bob-galaxy", link.deviceId)
        assertEquals(secret, link.secret)
        assertEquals(setOf("alice-pixel"), link.peers)
    }

    @Test fun allowsPlainHttpOnlyForLocalTestHosts() {
        assertTrue(EnrollmentLinkParser.parse("balarm://enroll?server=http%3A%2F%2F10.0.2.2%3A8000&device=dev-b&secret=$secret") != null)
        assertNull(EnrollmentLinkParser.parse("balarm://enroll?server=http%3A%2F%2Fexample.com&device=dev-b&secret=$secret"))
    }

    @Test fun rejectsBadLinks() {
        assertNull(EnrollmentLinkParser.parse("https://enroll?server=https%3A%2F%2Fa.example&device=dev-b&secret=$secret"))
        assertNull(EnrollmentLinkParser.parse("balarm://enroll?server=https%3A%2F%2Fa.example&device=Dev_B&secret=$secret"))
        assertNull(EnrollmentLinkParser.parse("balarm://enroll?server=https%3A%2F%2Fa.example&device=dev-b&secret=short"))
        assertNull(EnrollmentLinkParser.parse("balarm://enroll?server=https%3A%2F%2Fa.example&device=dev-b&secret=$secret&peers=dev-b"))
        assertNull(EnrollmentLinkParser.parse("balarm://enroll?device=dev-b&secret=$secret"))
        assertNull(EnrollmentLinkParser.parse("not a uri at all"))
    }
}
