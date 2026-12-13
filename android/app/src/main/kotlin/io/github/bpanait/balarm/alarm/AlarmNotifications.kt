package io.github.bpanait.balarm.alarm

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import io.github.bpanait.balarm.R
import io.github.bpanait.balarm.core.Session
import io.github.bpanait.balarm.ui.MainActivity

object AlarmNotifications {
    const val CHANNEL_ID = "balarm_alarm"
    const val NOTIFICATION_ID = 1001
    const val ACTION_LABEL_DISMISS = "Dismiss"

    fun createChannel(context: Context) {
        val channel = NotificationChannel(CHANNEL_ID, "Alarms", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Shown while Balarm is ringing, with a Dismiss button"
            // The sound comes from the alarm player, not from the notification.
            setSound(null, null)
            enableVibration(false)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            setBypassDnd(true) // only effective if the user grants it; not relied upon
        }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    fun ringing(context: Context, session: Session): Notification {
        val dismiss = PendingIntent.getService(
            context, 1,
            Intent(context, AlarmForegroundService::class.java).setAction(AlarmForegroundService.ACTION_DISMISS),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val open = PendingIntent.getActivity(
            context, 2,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val text = if (session.isLocalTest) "Test alarm" else "${session.senderId ?: "Someone"} needs your attention"
        return Notification.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("Balarm")
            .setContentText(text)
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(open)
            // Swiping the notification away (allowed for FGS notifications since Android 14)
            // is an explicit user action, so it stops the alarm like Dismiss.
            .setDeleteIntent(dismiss)
            .addAction(Notification.Action.Builder(null, ACTION_LABEL_DISMISS, dismiss).build())
            .build()
    }
}
