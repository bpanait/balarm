package io.github.bpanait.balarm.net

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import io.github.bpanait.balarm.data.LocalConfig
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Receiver events (received, playback_started, dismissed, ...) are persisted first and
 * then sent. Sending never blocks playback; failures are retried by WorkManager.
 * Event IDs are deterministic ("<alarm>:<type>") so retries are idempotent on the server.
 */
object EventOutbox {
    private const val TAG = "Balarm"
    private const val PREFS = "balarm_outbox"
    private const val KEY = "pending"
    private const val MAX_PENDING = 100
    private const val WORK_NAME = "balarm-event-sync"
    private val lock = Any()
    private val executor = Executors.newSingleThreadExecutor()

    fun enqueue(context: Context, alarmId: String, type: String, errorCode: String? = null, detail: String? = null) {
        val event = JSONObject()
            .put("alarm_id", alarmId)
            .put("event_id", "$alarmId:$type")
            .put("type", type)
            .put("device_time", Instant.now().toString())
            .put("error_code", errorCode ?: JSONObject.NULL)
            .put("detail", detail ?: JSONObject.NULL)
        Log.i(TAG, "BALARM_EVENT alarm=$alarmId type=$type error=${errorCode ?: "-"} detail=${detail ?: "-"}")
        synchronized(lock) {
            val pending = load(context)
            pending.put(event)
            while (pending.length() > MAX_PENDING) pending.remove(0)
            save(context, pending)
        }
        flushAsync(context.applicationContext)
    }

    fun flushAsync(context: Context) {
        executor.execute {
            if (!flush(context)) scheduleRetry(context)
        }
    }

    /** Sends pending events in order. Returns false if something should be retried later. */
    fun flush(context: Context): Boolean {
        val enrollment = LocalConfig(context).enrollment() ?: return true
        val client = BackendClient(enrollment)
        while (true) {
            val next = synchronized(lock) { load(context).optJSONObject(0) } ?: return true
            val resp = client.postEvent(
                next.getString("alarm_id"),
                next.getString("event_id"),
                next.getString("type"),
                next.getString("device_time"),
                next.optString("error_code").takeIf { !next.isNull("error_code") },
                next.optString("detail").takeIf { !next.isNull("detail") },
            )
            if (resp.retryable) {
                Log.w(TAG, "event delivery deferred: HTTP ${resp.code} ${resp.body.take(80)}")
                return false
            }
            if (!resp.ok) Log.w(TAG, "event dropped: HTTP ${resp.code} ${resp.body.take(200)}")
            synchronized(lock) {
                val pending = load(context)
                if (pending.length() > 0 && pending.getJSONObject(0).getString("event_id") == next.getString("event_id")) {
                    pending.remove(0)
                    save(context, pending)
                }
            }
        }
    }

    fun pendingCount(context: Context): Int = synchronized(lock) { load(context).length() }

    private fun scheduleRetry(context: Context) {
        val request = OneTimeWorkRequestBuilder<EventSyncWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK_NAME, ExistingWorkPolicy.KEEP, request)
    }

    private fun load(context: Context): JSONArray =
        JSONArray(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "[]"))

    private fun save(context: Context, events: JSONArray) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, events.toString()).commit()
    }
}

class EventSyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = if (EventOutbox.flush(applicationContext)) Result.success() else Result.retry()
}
