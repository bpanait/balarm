package io.github.bpanait.balarm

import android.app.Application
import android.util.Log
import io.github.bpanait.balarm.alarm.AlarmAudioController
import io.github.bpanait.balarm.alarm.AlarmNotifications
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.net.EventOutbox
import io.github.bpanait.balarm.net.Pairing
import io.github.bpanait.balarm.net.Registration

class BalarmApp : Application() {
    override fun onCreate() {
        super.onCreate()
        AlarmNotifications.createChannel(this)

        // A new process means any previous session is gone (START_NOT_STICKY). Reconcile it.
        val store = AlarmSessionStore(this)
        store.activeAlarmId?.let {
            Log.w("Balarm", "BALARM_SESSION interrupted alarm=$it")
            EventOutbox.enqueue(this, it, "playback_failed", "interrupted")
            store.activeAlarmId = null
        }
        AlarmAudioController.reconcileAfterRestart(this)

        if (LocalConfig(this).enrollment() != null) {
            Registration.requestPushRegistration(this)
            EventOutbox.flushAsync(this)
            Pairing.scheduleSync(this)
        }
    }
}
