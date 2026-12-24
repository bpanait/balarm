package io.github.bpanait.balarm.net

import android.content.Context
import android.util.Log
import io.github.bpanait.balarm.core.SendError
import io.github.bpanait.balarm.core.SentAlarm
import io.github.bpanait.balarm.data.LocalConfig
import org.json.JSONObject

/** Ringing another phone and following what happens. Blocking calls: run them off the main thread. */
object Ringing {
    private const val TAG = "Balarm"

    sealed interface Outcome {
        data class Sent(val alarm: SentAlarm) : Outcome
        /** The server refused, or could not be reached ([SendError.httpCode] -1). */
        data class Failed(val error: SendError, val activeAlarmId: String? = null) : Outcome
    }

    /** One attempt. Retrying with the same [idempotencyKey] can never ring twice. */
    fun send(context: Context, recipientId: String, idempotencyKey: String): Outcome {
        val enrollment = LocalConfig(context).enrollment() ?: return Outcome.Failed(SendError(401, "not_set_up"))
        val resp = BackendClient(enrollment).ring(recipientId, idempotencyKey)
        val json = resp.json()
        if (resp.ok && json != null) {
            val alarm = parse(json)
            Log.i(TAG, "BALARM_RING_SENT alarm=${alarm.id} to=$recipientId status=${alarm.status}")
            return Outcome.Sent(alarm)
        }
        Log.w(TAG, "ring failed: HTTP ${resp.code} ${resp.errorCode ?: ""}")
        val active = json?.optJSONObject("detail")?.optString("alarm_id")?.ifEmpty { null }
        return Outcome.Failed(SendError(resp.code, resp.errorCode), active)
    }

    /** The alarm's current state, or null if it could not be fetched this time. */
    fun fetch(context: Context, alarmId: String): SentAlarm? {
        val enrollment = LocalConfig(context).enrollment() ?: return null
        val resp = BackendClient(enrollment).alarm(alarmId)
        val json = resp.json()
        return if (resp.ok && json != null) parse(json) else null
    }

    fun parse(json: JSONObject): SentAlarm {
        val events = json.optJSONArray("events")
        var reason: String? = null
        var playing: Int? = null // seconds the phone said it will ring, which its settings may shorten
        if (events != null) {
            for (i in 0 until events.length()) {
                val e = events.getJSONObject(i)
                val type = e.optString("type")
                if (type in setOf("rejected", "playback_failed") && !e.isNull("error_code")) {
                    reason = e.optString("error_code")
                }
                if (type == "playback_started" && !e.isNull("detail")) {
                    playing = Regex("""duration_seconds=(\d+)""").find(e.optString("detail"))?.groupValues?.get(1)?.toIntOrNull()
                }
            }
        }
        return SentAlarm(
            id = json.getString("id"),
            status = json.optString("status"),
            senderView = json.optString("sender_view", json.optString("status")),
            durationSeconds = playing ?: json.optInt("duration_seconds", 60),
            submitError = if (json.isNull("submit_error")) null else json.optString("submit_error"),
            reason = reason,
        )
    }
}
