package io.github.bpanait.balarm.ui

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioManager
import android.os.PowerManager
import io.github.bpanait.balarm.alarm.AlarmNotifications
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.net.EventOutbox
import io.github.bpanait.balarm.net.Registration
import java.text.DateFormat
import java.util.Date

/** Local readiness checks. Passing them is not proof that remote alarms will arrive. */
object Readiness {
    enum class Level { OK, WARN, FAIL }

    data class Check(val label: String, val level: Level, val detail: String)

    fun run(context: Context): List<Check> {
        val config = LocalConfig(context)
        val enrollment = config.enrollment()
        val nm = context.getSystemService(NotificationManager::class.java)
        val audio = context.getSystemService(AudioManager::class.java)
        val checks = mutableListOf<Check>()

        checks += when {
            enrollment == null -> Check("Set up", Level.FAIL, "Open a setup link or an invitation on this phone")
            config.syncError == "removed" ->
                Check("Set up", Level.FAIL, "The server no longer accepts this phone; set it up again with a new link")
            else -> Check("Set up", Level.OK, "${config.displayName} on ${enrollment.serverUrl.removePrefix("https://")}")
        }
        if (enrollment != null) {
            val peers = config.peers()
            val accepted = config.policy()?.authorizedSenders.orEmpty()
            checks += if (accepted.isEmpty()) {
                Check("Paired", Level.WARN, "Nobody can ring this phone yet; invite someone below")
            } else {
                Check("Paired", Level.OK, "Can be rung by " + peers.filter { it.id in accepted }.joinToString { it.name })
            }
        }

        checks += if (Registration.firebaseAvailable(context)) {
            Check("Firebase", Level.OK, "Configured")
        } else {
            Check("Firebase", Level.FAIL, "This build has no google-services.json; it cannot receive pushes")
        }

        val lastOk = config.lastRegistrationOkMs
        checks += when {
            config.fid == null && config.token == null -> Check("Push registration", Level.FAIL, "No FCM registration yet")
            lastOk > 0 -> Check(
                "Push registration", Level.OK,
                "${if (config.fid != null) "FID" else "Token"} uploaded ${DateFormat.getDateTimeInstance().format(Date(lastOk))}",
            )
            else -> Check("Push registration", Level.WARN, "Not uploaded yet${config.lastRegistrationError?.let { " ($it)" } ?: ""}")
        }

        checks += Check(
            "Reception", if (config.receptionEnabled) Level.OK else Level.WARN,
            if (config.receptionEnabled) "On" else "Off: remote alarms are ignored (turn it on in Settings)",
        )

        val notifGranted = context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        val channel = nm.getNotificationChannel(AlarmNotifications.CHANNEL_ID)
        checks += when {
            !notifGranted -> Check("Notifications", Level.FAIL, "Permission not granted: no visible Dismiss button")
            channel != null && channel.importance < NotificationManager.IMPORTANCE_HIGH ->
                Check("Notifications", Level.WARN, "Alarm channel importance lowered")
            else -> Check("Notifications", Level.OK, "Allowed")
        }

        val exact = context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
        checks += Check(
            "Alarms & reminders access", if (exact) Level.OK else Level.WARN,
            if (exact) "Granted" else "Not granted; Android 17 may block background alarm audio without it",
        )

        val filter = nm.currentInterruptionFilter
        val dndAllowsAlarms = when (filter) {
            NotificationManager.INTERRUPTION_FILTER_ALL, NotificationManager.INTERRUPTION_FILTER_UNKNOWN -> true
            NotificationManager.INTERRUPTION_FILTER_ALARMS -> true
            NotificationManager.INTERRUPTION_FILTER_PRIORITY ->
                (nm.notificationPolicy.priorityCategories and NotificationManager.Policy.PRIORITY_CATEGORY_ALARMS) != 0
            else -> false
        }
        checks += Check(
            "Do Not Disturb", if (dndAllowsAlarms) Level.OK else Level.WARN,
            if (filter == NotificationManager.INTERRUPTION_FILTER_ALL) "Off" else if (dndAllowsAlarms) "On, alarms allowed" else "On and blocking alarms",
        )

        val vol = audio.getStreamVolume(AudioManager.STREAM_ALARM)
        val max = audio.getStreamMaxVolume(AudioManager.STREAM_ALARM)
        checks += Check(
            "Alarm volume", Level.OK,
            "$vol/$max now; raised to at least ${config.volumeFloorPercent}% while ringing",
        )

        val unrestricted = context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)
        checks += Check(
            "Battery", if (unrestricted) Level.OK else Level.WARN,
            if (unrestricted) "Unrestricted" else "Optimized; on Samsung also add Balarm to Never auto sleeping apps",
        )

        val pending = EventOutbox.pendingCount(context)
        if (pending > 0) checks += Check("Status reports", Level.WARN, "$pending waiting to be sent")
        return checks
    }
}
