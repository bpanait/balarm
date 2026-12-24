package io.github.bpanait.balarm.core

/** What the server reports about an alarm this phone sent (GET /alarms/{id}). */
data class SentAlarm(
    val id: String,
    /** requested, submitted, submission_failed, received, playback_started, dismissed, timed_out, playback_failed, rejected */
    val status: String,
    /** As [status], except "no_confirmation" once the request expired without word from the phone. */
    val senderView: String,
    val durationSeconds: Int,
    val submitError: String?,
    /** error_code of the receiver's rejected / playback_failed report, if any. */
    val reason: String?,
)

/** Why sending failed before there was an alarm to follow. */
data class SendError(val httpCode: Int, val code: String?)

enum class Tone { WAITING, GOOD, WARN, BAD }

/**
 * [final]: nothing more will happen, so stop checking. [canRetry]: offer to ring again (also when
 * a late report could still arrive, but the alarm can no longer ring).
 */
data class SenderStatus(val headline: String, val detail: String, val tone: Tone, val final: Boolean, val canRetry: Boolean = final)

/**
 * Plain-language status for the person who pressed Ring. Never claims that someone heard the
 * alarm: the phone can only report that it played it, and that someone pressed Dismiss.
 * Thresholds follow the design: a warning after 5 s without playback confirmation and
 * "Not confirmed" after 10 s, while still accepting late reports.
 */
object SenderStatusText {
    const val WARN_AFTER_MS = 5_000L
    const val NOT_CONFIRMED_AFTER_MS = 10_000L

    /** [phone] is the other phone's name as its owner chose it, e.g. "Sam's Galaxy". */
    fun describe(phone: String, alarm: SentAlarm?, elapsedMs: Long, error: SendError? = null, retrying: Boolean = false): SenderStatus {
        if (error != null) return sendError(phone, error)
        if (alarm == null) {
            return SenderStatus(
                "Sending…",
                if (retrying) "No connection to the Balarm server yet; still trying." else "Asking the server to ring $phone.",
                Tone.WAITING, false,
            )
        }
        return when (alarm.status) {
            "submission_failed" -> SenderStatus(
                "Couldn't send to $phone",
                "Google's push service didn't accept it (${alarm.submitError ?: "unknown error"}). Try again, or call them.",
                Tone.BAD, true,
            )
            "dismissed" -> SenderStatus("Dismissed on $phone", "Someone pressed Dismiss on $phone.", Tone.GOOD, true)
            "timed_out" -> SenderStatus(
                "Nobody dismissed it",
                "It rang on $phone for up to ${alarm.durationSeconds} seconds and stopped by itself. Try calling them.",
                Tone.WARN, true,
            )
            "playback_failed" -> SenderStatus("$phone couldn't ring", failureText(alarm.reason), Tone.BAD, true)
            "rejected" -> SenderStatus("$phone didn't ring", rejectionText(phone, alarm.reason), Tone.BAD, true)
            "playback_started" -> SenderStatus(
                "Ringing on $phone",
                "It rings for up to ${alarm.durationSeconds} seconds or until someone dismisses it. A ringing phone " +
                    "doesn't mean anyone heard it.",
                Tone.GOOD, false,
            )
            else -> waiting(phone, alarm, elapsedMs)
        }
    }

    private fun waiting(phone: String, alarm: SentAlarm, elapsedMs: Long): SenderStatus {
        val got = alarm.status == "received"
        if (alarm.senderView == "no_confirmation") {
            return SenderStatus(
                "Not confirmed",
                "$phone never confirmed that it got the alarm, so it won't ring now. It may be off, offline or " +
                    "restricted by battery saving. Try calling them.",
                Tone.BAD, final = false, canRetry = true, // a delayed report can still come in
            )
        }
        return when {
            elapsedMs >= NOT_CONFIRMED_AFTER_MS -> SenderStatus(
                "Not confirmed",
                (if (got) "$phone got it but hasn't confirmed it is ringing. " else "$phone hasn't confirmed it got it. ") +
                    "It may still ring; this screen keeps checking. Consider calling them.",
                Tone.WARN, false,
            )
            elapsedMs >= WARN_AFTER_MS -> SenderStatus(
                "Still waiting…",
                if (got) "$phone got it and should start ringing any moment." else "No word from $phone yet. Phones saving battery can take a few seconds.",
                Tone.WARN, false,
            )
            got -> SenderStatus("$phone got it", "Starting the alarm…", Tone.WAITING, false)
            else -> SenderStatus("Sent", "Waiting for $phone to confirm…", Tone.WAITING, false)
        }
    }

    private fun sendError(phone: String, error: SendError): SenderStatus = when {
        error.httpCode == -1 -> SenderStatus(
            "Couldn't reach the Balarm server",
            "Check this phone's internet connection, then try again. Nothing was sent.",
            Tone.BAD, true,
        )
        error.code == "not_paired" -> SenderStatus(
            "Not paired with $phone any more",
            "One of you unpaired. To ring each other again, pair with a new invitation.",
            Tone.BAD, true,
        )
        error.code == "recipient_not_registered" -> SenderStatus(
            "$phone isn't ready yet",
            "It hasn't finished setting up with Google's push service. Ask its owner to open Balarm while online.",
            Tone.BAD, true,
        )
        error.code == "rate_limited" -> SenderStatus(
            "Too many alarms",
            "$phone was rung several times in the last minute. Wait a moment, then try again.",
            Tone.WARN, true,
        )
        error.code == "alarm_active" -> SenderStatus(
            "Already ringing",
            "An alarm for $phone is already in progress.",
            Tone.WARN, true,
        )
        error.httpCode == 401 -> SenderStatus(
            "This phone isn't accepted any more",
            "The server no longer recognises this phone. Set it up again with a new setup link.",
            Tone.BAD, true,
        )
        else -> SenderStatus(
            "Couldn't ring $phone",
            "The server answered with an error (${error.code ?: "HTTP ${error.httpCode}"}). Try again later.",
            Tone.BAD, true,
        )
    }

    private fun rejectionText(phone: String, reason: String?): String = when (reason) {
        "reception_disabled" -> "Reception is turned off in Balarm on $phone."
        "expired", "issued_in_future" -> "It arrived too late, or the phone's clock is far off, so it was ignored for safety."
        "unauthorized_sender" -> "$phone doesn't list this phone as paired. Pair again with a new invitation."
        "busy" -> "It was already ringing with another alarm."
        else -> "$phone refused it" + (reason?.let { " ($it)" } ?: "") + "."
    }

    private fun failureText(reason: String?): String = when (reason) {
        "fgs_start_not_allowed", "fgs_security_exception", "fgs_illegal_state" ->
            "Android stopped Balarm from starting the alarm. On that phone, set Balarm's battery use to Unrestricted."
        "interrupted" -> "The alarm started but was cut off, for example by the phone restarting."
        else -> "Something on that phone stopped the sound" + (reason?.let { " ($it)" } ?: "") + ". Try calling them."
    }
}
