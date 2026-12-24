package io.github.bpanait.balarm.alarm

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import io.github.bpanait.balarm.core.AlarmRequest
import io.github.bpanait.balarm.core.AlarmSessionMachine
import io.github.bpanait.balarm.core.Effect
import io.github.bpanait.balarm.core.Session
import io.github.bpanait.balarm.core.SessionEvent
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.net.EventOutbox
import java.util.UUID

/** Owns one alarm session: notification, playback, bounded timeout, cleanup. */
class AlarmForegroundService : Service() {
    private val machine = AlarmSessionMachine()
    private val handler = Handler(Looper.getMainLooper())
    private var audio: AlarmAudioController? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private val timeoutRunnable = Runnable { dispatch(SessionEvent.Timeout(SystemClock.elapsedRealtime())) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START_REMOTE, ACTION_START_LOCAL_TEST -> {
                val incoming = sessionFrom(intent)
                // Promote immediately, before any other work. Re-promoting with the current
                // session keeps the original notification when a second request arrives.
                val shown = machine.current ?: incoming
                try {
                    startForeground(
                        AlarmNotifications.NOTIFICATION_ID,
                        AlarmNotifications.ringing(this, shown),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK,
                    )
                } catch (e: Exception) {
                    Log.e(TAG, "could not enter foreground", e)
                    if (!incoming.isLocalTest) {
                        EventOutbox.enqueue(this, incoming.alarmId, "playback_failed", "fgs_promote_${e.javaClass.simpleName}", e.message)
                    }
                    if (machine.current == null) stopSelf()
                    return START_NOT_STICKY
                }
                dispatch(SessionEvent.Start(incoming, SystemClock.elapsedRealtime()))
            }
            ACTION_DISMISS -> dispatch(SessionEvent.Dismiss)
            else -> if (machine.current == null) stopSelf()
        }
        // Never restart an old alarm after the OS kills the process.
        return START_NOT_STICKY
    }

    private fun dispatch(event: SessionEvent) {
        for (effect in machine.handle(event)) {
            when (effect) {
                is Effect.StartPlayback -> startPlayback(effect.session)
                Effect.StopPlayback -> stopPlayback()
                is Effect.ScheduleTimeout -> {
                    handler.removeCallbacks(timeoutRunnable)
                    handler.postDelayed(timeoutRunnable, (effect.atElapsedMs - SystemClock.elapsedRealtime()).coerceAtLeast(0))
                }
                is Effect.Report -> EventOutbox.enqueue(this, effect.alarmId, effect.type, effect.errorCode, effect.detail)
                Effect.StopService -> {
                    handler.removeCallbacks(timeoutRunnable)
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                }
            }
        }
    }

    private fun startPlayback(session: Session) {
        Log.i(TAG, "BALARM_SESSION start alarm=${session.alarmId} local=${session.isLocalTest} durationMs=${session.durationMs}")
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "balarm:alarm")
            .apply { acquire(session.durationMs + 10_000) }
        if (!session.isLocalTest) AlarmSessionStore(this).activeAlarmId = session.alarmId
        val controller = AlarmAudioController(this) { code ->
            handler.post { dispatch(SessionEvent.PlaybackFailed(code)) }
        }
        audio = controller
        val error = controller.start()
        dispatch(if (error == null) SessionEvent.PlaybackStarted else SessionEvent.PlaybackFailed(error))
    }

    private fun stopPlayback() {
        audio?.stop()
        audio = null
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
        AlarmSessionStore(this).activeAlarmId = null
        Log.i(TAG, "BALARM_SESSION stopped")
    }

    override fun onDestroy() {
        handler.removeCallbacks(timeoutRunnable)
        if (machine.current != null) {
            // Destroyed while ringing (e.g. stopped by the system): report it and clean up.
            machine.current?.let {
                if (!it.isLocalTest) EventOutbox.enqueue(this, it.alarmId, "playback_failed", "service_destroyed")
            }
            stopPlayback()
        }
        super.onDestroy()
    }

    private fun sessionFrom(intent: Intent): Session = if (intent.action == ACTION_START_LOCAL_TEST) {
        Session("local-" + UUID.randomUUID(), null, LOCAL_TEST_DURATION_MS, isLocalTest = true)
    } else {
        Session(
            alarmId = intent.getStringExtra(EXTRA_ALARM_ID)!!,
            senderId = intent.getStringExtra(EXTRA_SENDER_ID),
            durationMs = intent.getIntExtra(EXTRA_DURATION_SECONDS, 60) * 1000L,
            isLocalTest = false,
        )
    }

    companion object {
        private const val TAG = "Balarm"
        const val ACTION_START_REMOTE = "io.github.bpanait.balarm.action.START_REMOTE"
        const val ACTION_START_LOCAL_TEST = "io.github.bpanait.balarm.action.START_LOCAL_TEST"
        const val ACTION_DISMISS = "io.github.bpanait.balarm.action.DISMISS"
        private const val EXTRA_ALARM_ID = "alarm_id"
        private const val EXTRA_SENDER_ID = "sender_id"
        private const val EXTRA_DURATION_SECONDS = "duration_seconds"
        const val LOCAL_TEST_DURATION_MS = 10_000L

        /** Throws if the OS refuses a background foreground-service start; callers report it. */
        fun startRemote(context: Context, request: AlarmRequest, @Suppress("UNUSED_PARAMETER") receivedElapsed: Long) {
            val intent = Intent(context, AlarmForegroundService::class.java)
                .setAction(ACTION_START_REMOTE)
                .putExtra(EXTRA_ALARM_ID, request.alarmId)
                .putExtra(EXTRA_SENDER_ID, request.senderId)
                .putExtra(EXTRA_DURATION_SECONDS, request.durationSeconds)
            context.startForegroundService(intent)
        }

        fun startLocalTest(context: Context) {
            context.startForegroundService(
                Intent(context, AlarmForegroundService::class.java).setAction(ACTION_START_LOCAL_TEST)
            )
        }

        fun dismiss(context: Context) {
            context.startService(Intent(context, AlarmForegroundService::class.java).setAction(ACTION_DISMISS))
        }
    }
}
