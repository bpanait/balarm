package io.github.bpanait.balarm.data

import android.content.Context
import io.github.bpanait.balarm.core.VolumePlan

/**
 * Durable state that must survive process death: which alarm IDs were already claimed
 * (deduplication), the active session, and the volume-recovery marker.
 * Writes use commit() because a claim must be on disk before playback starts.
 */
class AlarmSessionStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("balarm_sessions", Context.MODE_PRIVATE)

    /** Returns true if this alarm ID was not seen before (and records it). */
    fun claim(alarmId: String, nowMs: Long): Boolean = synchronized(LOCK) {
        val seen = parseSeen(prefs.getString(K_SEEN, "").orEmpty())
            .filterValues { nowMs - it < RETAIN_MS }
            .toMutableMap()
        if (alarmId in seen) return false
        seen[alarmId] = nowMs
        val trimmed = seen.entries.sortedByDescending { it.value }.take(MAX_SEEN)
        // If the write fails (e.g. disk full) ring anyway: a missed alarm is worse than a rare duplicate.
        prefs.edit().putString(K_SEEN, trimmed.joinToString(";") { "${it.key}=${it.value}" }).commit()
        true
    }

    var activeAlarmId: String?
        get() = prefs.getString(K_ACTIVE, null)
        set(v) { prefs.edit().putString(K_ACTIVE, v).commit() }

    fun saveVolumePlan(plan: VolumePlan) {
        prefs.edit().putInt(K_VOL_ORIGINAL, plan.original).putInt(K_VOL_TARGET, plan.target).commit()
    }

    fun volumePlan(): VolumePlan? {
        if (!prefs.contains(K_VOL_ORIGINAL)) return null
        return VolumePlan(prefs.getInt(K_VOL_ORIGINAL, 0), prefs.getInt(K_VOL_TARGET, 0))
    }

    fun clearVolumePlan() {
        prefs.edit().remove(K_VOL_ORIGINAL).remove(K_VOL_TARGET).commit()
    }

    var volumeRecoveryNotice: String?
        get() = prefs.getString(K_VOL_NOTICE, null)
        set(v) { prefs.edit().putString(K_VOL_NOTICE, v).apply() }

    private fun parseSeen(raw: String): Map<String, Long> = raw.split(";").mapNotNull { entry ->
        val i = entry.indexOf('=')
        if (i <= 0) null else entry.substring(i + 1).toLongOrNull()?.let { entry.substring(0, i) to it }
    }.toMap()

    private companion object {
        val LOCK = Any()
        const val RETAIN_MS = 24L * 60 * 60 * 1000
        const val MAX_SEEN = 500
        const val K_SEEN = "seen_alarm_ids"
        const val K_ACTIVE = "active_alarm_id"
        const val K_VOL_ORIGINAL = "volume_original"
        const val K_VOL_TARGET = "volume_target"
        const val K_VOL_NOTICE = "volume_recovery_notice"
    }
}
