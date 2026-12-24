package io.github.bpanait.balarm.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AlarmSessionMachineTest {
    private val remote = Session("alarm-1", "device-a", 60_000, isLocalTest = false)
    private val local = Session("local-1", null, 10_000, isLocalTest = true)

    private fun ringing(session: Session = remote): AlarmSessionMachine = AlarmSessionMachine().also {
        it.handle(SessionEvent.Start(session, 1_000))
        it.handle(SessionEvent.PlaybackStarted)
    }

    @Test fun startPlaysAndSchedulesFixedDeadline() {
        val m = AlarmSessionMachine()
        val effects = m.handle(SessionEvent.Start(remote, 1_000))
        assertEquals(listOf(Effect.StartPlayback(remote), Effect.ScheduleTimeout(61_000)), effects)
        assertTrue(m.state is SessionState.Starting)
    }

    @Test fun playbackStartedIsReportedWithTheDurationUsed() {
        val m = AlarmSessionMachine()
        m.handle(SessionEvent.Start(remote, 0))
        assertEquals(
            listOf(Effect.Report("alarm-1", "playback_started", detail = "duration_seconds=60")),
            m.handle(SessionEvent.PlaybackStarted),
        )
        assertTrue(m.state is SessionState.Ringing)
    }

    @Test fun dismissStopsAndReportsOnce() {
        val m = ringing()
        assertEquals(
            listOf(Effect.StopPlayback, Effect.Report("alarm-1", "dismissed"), Effect.StopService),
            m.handle(SessionEvent.Dismiss),
        )
        assertEquals(SessionState.Idle, m.state)
        // A second tap only makes sure the service is gone; nothing more is reported.
        assertEquals(listOf(Effect.StopService), m.handle(SessionEvent.Dismiss))
    }

    @Test fun timeoutAtDeadlineReportsTimedOut() {
        val m = ringing()
        assertEquals(
            listOf(Effect.StopPlayback, Effect.Report("alarm-1", "timed_out"), Effect.StopService),
            m.handle(SessionEvent.Timeout(61_000)),
        )
    }

    @Test fun earlyTimeoutKeepsOriginalDeadline() {
        val m = ringing()
        assertEquals(listOf(Effect.ScheduleTimeout(61_000)), m.handle(SessionEvent.Timeout(30_000)))
        assertTrue(m.state is SessionState.Ringing)
    }

    @Test fun duplicateDeliveryDoesNotRestartOrExtend() {
        val m = ringing()
        assertEquals(emptyList<Effect>(), m.handle(SessionEvent.Start(remote, 50_000)))
        assertEquals(61_000, (m.state as SessionState.Ringing).deadlineElapsedMs)
    }

    @Test fun secondAlarmWhileRingingIsRejectedAsBusy() {
        val m = ringing()
        val other = remote.copy(alarmId = "alarm-2")
        assertEquals(listOf(Effect.Report("alarm-2", "rejected", "busy")), m.handle(SessionEvent.Start(other, 5_000)))
        assertEquals("alarm-1", m.current?.alarmId)
    }

    @Test fun playbackFailureEndsSession() {
        val m = AlarmSessionMachine()
        m.handle(SessionEvent.Start(remote, 0))
        assertEquals(
            listOf(Effect.StopPlayback, Effect.Report("alarm-1", "playback_failed", "player_IOException"), Effect.StopService),
            m.handle(SessionEvent.PlaybackFailed("player_IOException")),
        )
    }

    @Test fun localTestNeverReports() {
        val m = AlarmSessionMachine()
        val all = m.handle(SessionEvent.Start(local, 0)) + m.handle(SessionEvent.PlaybackStarted) + m.handle(SessionEvent.Dismiss)
        assertTrue(all.none { it is Effect.Report })
        assertTrue(Effect.StopPlayback in all)
    }

    @Test fun canRingAgainAfterFinishing() {
        val m = ringing()
        m.handle(SessionEvent.Dismiss)
        val next = remote.copy(alarmId = "alarm-3")
        assertEquals(Effect.StartPlayback(next), m.handle(SessionEvent.Start(next, 100_000)).first())
    }
}
