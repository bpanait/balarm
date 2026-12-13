package io.github.bpanait.balarm.core

import java.time.Duration
import java.time.Instant
import java.time.format.DateTimeParseException
import java.util.UUID

/** What this phone accepts. Remote requests cannot override any of it. */
data class ReceiverPolicy(
    val deviceId: String,
    val authorizedSenders: Set<String>,
    val receptionEnabled: Boolean,
    val maxDurationSeconds: Int,
)

data class AlarmRequest(
    val alarmId: String,
    val senderId: String,
    val recipientId: String,
    val issuedAt: Instant,
    val expiresAt: Instant,
    /** Already capped by the local maximum. */
    val durationSeconds: Int,
)

sealed interface Validation {
    data class Accepted(val request: AlarmRequest) : Validation

    /**
     * [alarmId] is non-null only when the message was clearly addressed to this phone,
     * so the backend should hear why it did not ring.
     */
    data class Rejected(val reason: String, val alarmId: String?) : Validation
}

object AlarmRequestValidator {
    const val MAX_LIFETIME_SECONDS = 300L
    const val MAX_CLOCK_SKEW_SECONDS = 120L

    fun validate(data: Map<String, String>, now: Instant, policy: ReceiverPolicy): Validation {
        if (data["type"] != "ring") return Validation.Rejected("not_ring", null)
        if (data["schema_version"] != "1") return Validation.Rejected("unsupported_schema", null)
        val alarmId = data["alarm_id"]?.takeIf(::isCanonicalUuid)
            ?: return Validation.Rejected("invalid_alarm_id", null)
        val recipient = data["recipient_id"]
        if (recipient != policy.deviceId) return Validation.Rejected("wrong_recipient", null)

        val sender = data["sender_id"] ?: return Validation.Rejected("invalid_sender", alarmId)
        if (sender !in policy.authorizedSenders) return Validation.Rejected("unauthorized_sender", alarmId)
        if (!policy.receptionEnabled) return Validation.Rejected("reception_disabled", alarmId)

        val issued = parseInstant(data["issued_at"]) ?: return Validation.Rejected("invalid_timestamps", alarmId)
        val expires = parseInstant(data["expires_at"]) ?: return Validation.Rejected("invalid_timestamps", alarmId)
        if (!expires.isAfter(issued) || Duration.between(issued, expires).seconds > MAX_LIFETIME_SECONDS) {
            return Validation.Rejected("invalid_timestamps", alarmId)
        }
        if (issued.isAfter(now.plusSeconds(MAX_CLOCK_SKEW_SECONDS))) {
            return Validation.Rejected("issued_in_future", alarmId)
        }
        if (!now.isBefore(expires)) return Validation.Rejected("expired", alarmId)

        val requested = data["duration_seconds"]?.toIntOrNull()
        if (requested == null || requested < 1) return Validation.Rejected("invalid_duration", alarmId)
        val duration = minOf(requested, policy.maxDurationSeconds)
        return Validation.Accepted(AlarmRequest(alarmId, sender, recipient, issued, expires, duration))
    }

    private fun parseInstant(value: String?): Instant? = try {
        value?.let(Instant::parse)
    } catch (e: DateTimeParseException) {
        null
    }

    private fun isCanonicalUuid(value: String): Boolean = try {
        UUID.fromString(value).toString() == value
    } catch (e: IllegalArgumentException) {
        false
    }
}
