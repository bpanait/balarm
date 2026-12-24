package io.github.bpanait.balarm.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SenderStatusTextTest {
    private val phone = "Sam's Galaxy"

    private fun alarm(status: String, view: String = status, reason: String? = null, submitError: String? = null) =
        SentAlarm("a1", status, view, 60, submitError, reason)

    private fun say(a: SentAlarm?, ms: Long = 0, error: SendError? = null) = SenderStatusText.describe(phone, a, ms, error)

    @Test fun `sending before the server answers`() {
        val s = say(null)
        assertEquals("Sending…", s.headline)
        assertFalse(s.final)
    }

    @Test fun `waiting escalates at 5 and 10 seconds but keeps checking`() {
        assertEquals("Sent", say(alarm("submitted"), 4_999).headline)
        assertEquals("Still waiting…", say(alarm("submitted"), 5_000).headline)
        val late = say(alarm("submitted"), 10_000)
        assertEquals("Not confirmed", late.headline)
        assertFalse("late reports must still be shown", late.final)
        assertEquals(Tone.WARN, late.tone)
    }

    @Test fun `received but not yet playing`() {
        assertEquals("$phone got it", say(alarm("received"), 1_000).headline)
        assertTrue(say(alarm("received"), 6_000).detail.contains("got it"))
    }

    @Test fun `expired without confirmation offers a retry but keeps listening for late reports`() {
        val s = say(alarm("submitted", view = "no_confirmation"), 31_000)
        assertEquals("Not confirmed", s.headline)
        assertFalse(s.final)
        assertTrue(s.canRetry)
        assertEquals(Tone.BAD, s.tone)
        assertFalse(say(alarm("submitted"), 12_000).canRetry)
        assertTrue(say(alarm("dismissed")).canRetry)
    }

    @Test fun `ringing never claims it was heard`() {
        val s = say(alarm("playback_started"), 3_000)
        assertEquals("Ringing on $phone", s.headline)
        assertFalse(s.final)
        assertTrue(s.detail.contains("doesn't mean anyone heard it"))
    }

    @Test fun `terminal outcomes are final`() {
        assertEquals("Dismissed on $phone", say(alarm("dismissed")).headline)
        assertTrue(say(alarm("dismissed")).final)
        assertEquals("Nobody dismissed it", say(alarm("timed_out")).headline)
        assertTrue(say(alarm("timed_out")).final)
        assertTrue(say(alarm("submission_failed", submitError = "UNREGISTERED")).detail.contains("UNREGISTERED"))
    }

    @Test fun `receiver reasons are explained`() {
        assertTrue(say(alarm("rejected", reason = "reception_disabled")).detail.contains("Reception is turned off"))
        assertTrue(say(alarm("rejected", reason = "unauthorized_sender")).detail.contains("Pair again"))
        assertTrue(say(alarm("playback_failed", reason = "fgs_start_not_allowed")).detail.contains("Unrestricted"))
        assertTrue(say(alarm("rejected", reason = "something_new")).detail.contains("something_new"))
    }

    @Test fun `send errors are final and specific`() {
        assertEquals("Couldn't reach the Balarm server", say(null, error = SendError(-1, null)).headline)
        assertEquals("Not paired with $phone any more", say(null, error = SendError(403, "not_paired")).headline)
        assertEquals("Too many alarms", say(null, error = SendError(429, "rate_limited")).headline)
        assertEquals("$phone isn't ready yet", say(null, error = SendError(409, "recipient_not_registered")).headline)
        assertEquals("This phone isn't accepted any more", say(null, error = SendError(401, "unauthorized")).headline)
        assertTrue(say(null, error = SendError(500, null)).detail.contains("HTTP 500"))
        assertTrue(say(null, error = SendError(403, "not_paired")).final)
    }
}
