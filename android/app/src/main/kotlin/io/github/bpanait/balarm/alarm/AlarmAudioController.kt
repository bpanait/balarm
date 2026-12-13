package io.github.bpanait.balarm.alarm

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.VibratorManager
import android.util.Log
import io.github.bpanait.balarm.R
import io.github.bpanait.balarm.core.VolumePolicy
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.data.LocalConfig

/**
 * Owns the player, the alarm-stream volume change, vibration and audio focus for one session.
 * Only the alarm stream is touched; ringtone and media volumes are never changed.
 */
class AlarmAudioController(private val context: Context, private val onError: (String) -> Unit) {
    private val audio = context.getSystemService(AudioManager::class.java)
    private val store = AlarmSessionStore(context)
    private val config = LocalConfig(context)
    private var player: MediaPlayer? = null
    private var focusRequest: AudioFocusRequest? = null
    private var vibrating = false

    private val attributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ALARM)
        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
        .build()

    /** Returns null on success, or an error code. */
    fun start(): String? {
        raiseVolume()
        requestFocus()
        val error = startPlayer()
        if (error != null) return error
        if (config.vibrate) startVibration()
        return null
    }

    fun stop() {
        player?.let {
            try {
                if (it.isPlaying) it.stop()
            } catch (e: IllegalStateException) {
                // already stopped
            }
            it.release()
        }
        player = null
        if (vibrating) {
            context.getSystemService(VibratorManager::class.java).cancel()
            vibrating = false
        }
        focusRequest?.let { audio.abandonAudioFocusRequest(it) }
        focusRequest = null
        restoreVolume()
    }

    private fun raiseVolume() {
        val stream = AudioManager.STREAM_ALARM
        val current = audio.getStreamVolume(stream)
        val plan = VolumePolicy.plan(
            current, audio.getStreamMinVolume(stream), audio.getStreamMaxVolume(stream), config.volumeFloorPercent,
        ) ?: return
        // Record the marker first, so a crash mid-session can still be reconciled at next start.
        store.saveVolumePlan(plan)
        try {
            audio.setStreamVolume(stream, plan.target, 0)
            Log.i(TAG, "BALARM_VOLUME raised alarm stream ${plan.original} -> ${plan.target}")
        } catch (e: SecurityException) {
            store.clearVolumePlan()
            Log.w(TAG, "BALARM_VOLUME could not raise alarm volume: ${e.message}")
        }
    }

    private fun restoreVolume() {
        val plan = store.volumePlan() ?: return
        val now = audio.getStreamVolume(AudioManager.STREAM_ALARM)
        if (VolumePolicy.shouldRestore(plan, now)) {
            try {
                audio.setStreamVolume(AudioManager.STREAM_ALARM, plan.original, 0)
                Log.i(TAG, "BALARM_VOLUME restored alarm stream to ${plan.original}")
            } catch (e: SecurityException) {
                Log.w(TAG, "BALARM_VOLUME restore failed: ${e.message}")
            }
        } else {
            Log.i(TAG, "BALARM_VOLUME left at $now (user changed it from ${plan.target})")
        }
        store.clearVolumePlan()
    }

    private fun requestFocus() {
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes)
            .build()
        val result = audio.requestAudioFocus(request)
        focusRequest = request
        Log.i(TAG, "BALARM_FOCUS result=$result")
    }

    private fun startPlayer(): String? {
        val mp = MediaPlayer()
        return try {
            mp.setAudioAttributes(attributes)
            context.resources.openRawResourceFd(R.raw.balarm_alarm).use { afd ->
                mp.setDataSource(afd.fileDescriptor, afd.startOffset, afd.length)
            }
            mp.isLooping = true
            mp.setOnErrorListener { _, what, extra ->
                onError("media_error_${what}_$extra")
                true
            }
            mp.prepare()
            mp.start()
            player = mp
            Log.i(TAG, "BALARM_PLAYBACK started")
            null
        } catch (e: Exception) {
            mp.release()
            Log.e(TAG, "BALARM_PLAYBACK failed", e)
            "player_${e.javaClass.simpleName}"
        }
    }

    private fun startVibration() {
        val vibrator = context.getSystemService(VibratorManager::class.java).defaultVibrator
        if (!vibrator.hasVibrator()) return
        val effect = VibrationEffect.createWaveform(longArrayOf(0, 600, 400), 0)
        vibrator.vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        vibrating = true
    }

    companion object {
        private const val TAG = "Balarm"

        /** Called at process start: undo a volume change left behind by a session that died. */
        fun reconcileAfterRestart(context: Context) {
            val store = AlarmSessionStore(context)
            val plan = store.volumePlan() ?: return
            val audio = context.getSystemService(AudioManager::class.java)
            val now = audio.getStreamVolume(AudioManager.STREAM_ALARM)
            if (VolumePolicy.shouldRestore(plan, now)) {
                try {
                    audio.setStreamVolume(AudioManager.STREAM_ALARM, plan.original, 0)
                    Log.i(TAG, "BALARM_VOLUME restored after interrupted session")
                } catch (e: SecurityException) {
                    store.volumeRecoveryNotice = "An interrupted alarm left the alarm volume raised."
                }
            } else {
                store.volumeRecoveryNotice =
                    "An alarm was interrupted. Alarm volume is now $now; it was ${plan.original} before. Adjust it if needed."
            }
            store.clearVolumePlan()
        }
    }
}
