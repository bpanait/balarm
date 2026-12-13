package io.github.bpanait.balarm.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class AlarmRequestValidatorTest {
    private val now = Instant.parse("2026-12-13T16:30:05Z")
    private val policy = ReceiverPolicy("device-b", setOf("device-a"), receptionEnabled = true, maxDurationSeconds = 60)
    private val alarmId = "6fa7c695-1df6-4c69-99ad-cf3c0f605680"

    private fun payload(vararg overrides: Pair<String, String?>): Map<String, String> {
        val base = mutableMapOf<String, String?>(
            "type" to "ring",
            "schema_version" to "1",
            "alarm_id" to alarmId,
            "sender_id" to "device-a",
            "recipient_id" to "device-b",
            "issued_at" to "2026-12-13T16:30:00Z",
            "expires_at" to "2026-12-13T16:30:30Z",
            "duration_seconds" to "60",
        )
        overrides.forEach { (k, v) -> base[k] = v }
        @Suppress("UNCHECKED_CAST")
        return base.filterValues { it != null } as Map<String, String>
    }

    private fun rejected(data: Map<String, String>, at: Instant = now, p: ReceiverPolicy = policy) =
        AlarmRequestValidator.validate(data, at, p) as Validation.Rejected

    @Test fun acceptsValidRequest() {
        val r = AlarmRequestValidator.validate(payload(), now, policy) as Validation.Accepted
        assertEquals(alarmId, r.request.alarmId)
        assertEquals("device-a", r.request.senderId)
        assertEquals(60, r.request.durationSeconds)
    }

    @Test fun acceptsMillisecondTimestampsFromBackend() {
        val r = AlarmRequestValidator.validate(
            payload("issued_at" to "2026-12-13T16:30:00.123Z", "expires_at" to "2026-12-13T16:30:30.123Z"), now, policy,
        )
        assertTrue(r is Validation.Accepted)
    }

    @Test fun localMaximumCapsRemoteDuration() {
        val r = AlarmRequestValidator.validate(payload("duration_seconds" to "600"), now, policy) as Validation.Accepted
        assertEquals(60, r.request.durationSeconds)
        val shorter = AlarmRequestValidator.validate(payload("duration_seconds" to "8"), now, policy) as Validation.Accepted
        assertEquals(8, shorter.request.durationSeconds)
    }

    @Test fun rejectsExpiredRequestAndReportsIt() {
        val r = rejected(payload(), at = Instant.parse("2026-12-13T16:30:30Z"))
        assertEquals("expired", r.reason)
        assertEquals(alarmId, r.alarmId)
    }

    @Test fun rejectsUnauthorizedSender() {
        val r = rejected(payload("sender_id" to "mallory"))
        assertEquals("unauthorized_sender", r.reason)
        assertEquals(alarmId, r.alarmId)
    }

    @Test fun disabledReceptionWinsOverValidRequest() {
        val r = rejected(payload(), p = policy.copy(receptionEnabled = false))
        assertEquals("reception_disabled", r.reason)
    }

    @Test fun messagesForOtherDevicesAreNotReported() {
        val r = rejected(payload("recipient_id" to "device-c"))
        assertEquals("wrong_recipient", r.reason)
        assertEquals(null, r.alarmId)
    }

    @Test fun rejectsMalformedPayloads() {
        assertEquals("not_ring", rejected(payload("type" to "chat")).reason)
        assertEquals("unsupported_schema", rejected(payload("schema_version" to "2")).reason)
        assertEquals("invalid_alarm_id", rejected(payload("alarm_id" to "not-a-uuid")).reason)
        assertEquals("invalid_alarm_id", rejected(payload("alarm_id" to alarmId.uppercase())).reason)
        assertEquals("invalid_timestamps", rejected(payload("issued_at" to "yesterday")).reason)
        assertEquals("invalid_timestamps", rejected(payload("expires_at" to null)).reason)
        assertEquals("invalid_duration", rejected(payload("duration_seconds" to "0")).reason)
        assertEquals("invalid_duration", rejected(payload("duration_seconds" to "abc")).reason)
    }

    @Test fun rejectsImplausibleLifetimes() {
        assertEquals("invalid_timestamps", rejected(payload("expires_at" to "2026-12-13T16:29:59Z")).reason)
        assertEquals("invalid_timestamps", rejected(payload("expires_at" to "2026-12-13T17:30:00Z")).reason)
    }

    @Test fun rejectsRequestsFromTheFuture() {
        val r = rejected(
            payload("issued_at" to "2026-12-13T16:40:00Z", "expires_at" to "2026-12-13T16:40:30Z"),
        )
        assertEquals("issued_in_future", r.reason)
    }
}
