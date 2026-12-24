package io.github.bpanait.balarm.push

import android.app.ForegroundServiceStartNotAllowedException
import android.os.SystemClock
import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import io.github.bpanait.balarm.alarm.AlarmForegroundService
import io.github.bpanait.balarm.core.AlarmRequestValidator
import io.github.bpanait.balarm.core.Validation
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.net.EventOutbox
import io.github.bpanait.balarm.net.Pairing
import io.github.bpanait.balarm.net.Registration
import java.time.Instant

/**
 * Entry point for pushes. Keep this fast: validate, claim, and hand over to the
 * foreground service while the high-priority message's background-start exemption lasts.
 */
class BalarmMessagingService : FirebaseMessagingService() {

    override fun onRegistered(fid: String) {
        Registration.onAddress(applicationContext, fid = fid)
    }

    override fun onNewToken(token: String) {
        Registration.onAddress(applicationContext, token = token)
    }

    override fun onMessageReceived(message: RemoteMessage) {
        val receivedElapsed = SystemClock.elapsedRealtime()
        val priority = priorityName(message.priority)
        val originalPriority = priorityName(message.originalPriority)
        Log.i(TAG, "BALARM_PUSH id=${message.messageId} priority=$priority original=$originalPriority")

        if (message.data["type"] == "sync") {
            // A pairing changed on the server (someone accepted an invitation or unpaired).
            Log.i(TAG, "BALARM_SYNC_PUSH reason=${message.data["reason"] ?: "-"}")
            Pairing.scheduleSync(this)
            return
        }

        val policy = LocalConfig(this).policy()
        if (policy == null) {
            Log.w(TAG, "push ignored: this phone is not enrolled")
            return
        }
        when (val result = AlarmRequestValidator.validate(message.data, Instant.now(), policy)) {
            is Validation.Rejected -> {
                Log.w(TAG, "BALARM_REJECTED reason=${result.reason} alarm=${result.alarmId ?: "-"}")
                result.alarmId?.let {
                    if (AlarmSessionStore(this).claim(it, System.currentTimeMillis())) {
                        EventOutbox.enqueue(this, it, "rejected", errorCode = result.reason)
                    }
                }
            }
            is Validation.Accepted -> {
                val request = result.request
                if (!AlarmSessionStore(this).claim(request.alarmId, System.currentTimeMillis())) {
                    Log.i(TAG, "BALARM_DUPLICATE alarm=${request.alarmId}")
                    return
                }
                EventOutbox.enqueue(
                    this, request.alarmId, "received",
                    detail = "priority=$priority original=$originalPriority",
                )
                try {
                    AlarmForegroundService.startRemote(this, request, receivedElapsed)
                } catch (e: ForegroundServiceStartNotAllowedException) {
                    Log.e(TAG, "foreground service start not allowed", e)
                    EventOutbox.enqueue(this, request.alarmId, "playback_failed", "fgs_start_not_allowed", "priority=$priority")
                } catch (e: SecurityException) {
                    Log.e(TAG, "foreground service start refused", e)
                    EventOutbox.enqueue(this, request.alarmId, "playback_failed", "fgs_security_exception", e.message)
                } catch (e: IllegalStateException) {
                    Log.e(TAG, "foreground service start failed", e)
                    EventOutbox.enqueue(this, request.alarmId, "playback_failed", "fgs_illegal_state", e.message)
                }
            }
        }
    }

    private fun priorityName(p: Int): String = when (p) {
        RemoteMessage.PRIORITY_HIGH -> "high"
        RemoteMessage.PRIORITY_NORMAL -> "normal"
        else -> "unknown"
    }

    private companion object {
        const val TAG = "Balarm"
    }
}
