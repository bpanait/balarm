package io.github.bpanait.balarm.core

/** One alarm session. Local test sessions never report to the backend. */
data class Session(
    val alarmId: String,
    val senderId: String?,
    val durationMs: Long,
    val isLocalTest: Boolean,
)

sealed interface SessionEvent {
    data class Start(val session: Session, val nowElapsedMs: Long) : SessionEvent
    data object PlaybackStarted : SessionEvent
    data class PlaybackFailed(val code: String) : SessionEvent
    data object Dismiss : SessionEvent
    data class Timeout(val nowElapsedMs: Long) : SessionEvent
}

sealed interface Effect {
    data class StartPlayback(val session: Session) : Effect
    data object StopPlayback : Effect
    data class ScheduleTimeout(val atElapsedMs: Long) : Effect
    data class Report(val alarmId: String, val type: String, val errorCode: String? = null, val detail: String? = null) : Effect
    data object StopService : Effect
}

sealed interface SessionState {
    data object Idle : SessionState
    data class Starting(val session: Session, val deadlineElapsedMs: Long) : SessionState
    data class Ringing(val session: Session, val deadlineElapsedMs: Long) : SessionState
}

/**
 * Lifecycle of the single alarm a phone may ring at a time. Pure logic: the service
 * performs the returned effects. Rules: one session at a time, duplicates never restart
 * or extend it, the deadline is fixed when the session starts, and every remote session
 * ends with exactly one terminal report.
 */
class AlarmSessionMachine {
    var state: SessionState = SessionState.Idle
        private set

    val current: Session?
        get() = when (val s = state) {
            is SessionState.Starting -> s.session
            is SessionState.Ringing -> s.session
            SessionState.Idle -> null
        }

    fun handle(event: SessionEvent): List<Effect> {
        val s = state
        return when (event) {
            is SessionEvent.Start -> when (s) {
                SessionState.Idle -> {
                    val deadline = event.nowElapsedMs + event.session.durationMs
                    state = SessionState.Starting(event.session, deadline)
                    listOf(Effect.StartPlayback(event.session), Effect.ScheduleTimeout(deadline))
                }
                is SessionState.Starting, is SessionState.Ringing -> {
                    val active = current!!
                    if (event.session.alarmId == active.alarmId) {
                        emptyList() // duplicate delivery: never restart or extend
                    } else {
                        report(event.session, "rejected", "busy")
                    }
                }
            }

            SessionEvent.PlaybackStarted -> when (s) {
                is SessionState.Starting -> {
                    state = SessionState.Ringing(s.session, s.deadlineElapsedMs)
                    // Tell the sender how long it will ring: this phone's own limit may be shorter than asked.
                    report(s.session, "playback_started", detail = "duration_seconds=${s.session.durationMs / 1000}")
                }
                else -> emptyList()
            }

            is SessionEvent.PlaybackFailed -> when (s) {
                is SessionState.Starting -> finish(s.session, "playback_failed", event.code)
                is SessionState.Ringing -> finish(s.session, "playback_failed", event.code)
                SessionState.Idle -> emptyList()
            }

            SessionEvent.Dismiss -> when (s) {
                is SessionState.Starting -> finish(s.session, "dismissed")
                is SessionState.Ringing -> finish(s.session, "dismissed")
                SessionState.Idle -> listOf(Effect.StopService)
            }

            is SessionEvent.Timeout -> {
                val (session, deadline) = when (s) {
                    is SessionState.Starting -> s.session to s.deadlineElapsedMs
                    is SessionState.Ringing -> s.session to s.deadlineElapsedMs
                    SessionState.Idle -> return emptyList()
                }
                if (event.nowElapsedMs >= deadline) {
                    finish(session, "timed_out")
                } else {
                    listOf(Effect.ScheduleTimeout(deadline)) // early wake-up: keep the original deadline
                }
            }
        }
    }

    private fun finish(session: Session, type: String, errorCode: String? = null): List<Effect> {
        state = SessionState.Idle
        return listOf(Effect.StopPlayback) + report(session, type, errorCode) + Effect.StopService
    }

    private fun report(session: Session, type: String, errorCode: String? = null, detail: String? = null): List<Effect> =
        if (session.isLocalTest) emptyList() else listOf(Effect.Report(session.alarmId, type, errorCode, detail))
}
