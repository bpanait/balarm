package io.github.bpanait.balarm.data

import android.content.Context
import io.github.bpanait.balarm.core.EnrollmentLink
import io.github.bpanait.balarm.core.ReceiverPolicy

/** Local settings and enrollment. The credential is stored encrypted via [SecretBox]. */
class LocalConfig(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("balarm_config", Context.MODE_PRIVATE)

    data class Enrollment(val serverUrl: String, val deviceId: String, val secret: String, val peers: Set<String>) {
        val credential: String get() = "$deviceId.$secret"
    }

    fun enrollment(): Enrollment? {
        val server = prefs.getString(K_SERVER, null) ?: return null
        val device = prefs.getString(K_DEVICE, null) ?: return null
        val secret = prefs.getString(K_SECRET, null)?.let(SecretBox::decrypt) ?: return null
        val peers = prefs.getStringSet(K_PEERS, emptySet()).orEmpty().toSet()
        return Enrollment(server, device, secret, peers)
    }

    fun saveEnrollment(link: EnrollmentLink) {
        prefs.edit()
            .putString(K_SERVER, link.serverUrl)
            .putString(K_DEVICE, link.deviceId)
            .putString(K_SECRET, SecretBox.encrypt(link.secret))
            .putStringSet(K_PEERS, link.peers)
            .remove(K_LAST_REG_OK)
            .remove(K_LAST_REG_ERROR)
            .commit()
    }

    var receptionEnabled: Boolean
        get() = prefs.getBoolean(K_RECEPTION, true)
        set(v) { prefs.edit().putBoolean(K_RECEPTION, v).commit() }

    /** Minimum alarm-stream volume while ringing, as a percentage of maximum. */
    var volumeFloorPercent: Int
        get() = prefs.getInt(K_VOLUME_FLOOR, 80)
        set(v) { prefs.edit().putInt(K_VOLUME_FLOOR, v.coerceIn(0, 100)).apply() }

    var vibrate: Boolean
        get() = prefs.getBoolean(K_VIBRATE, true)
        set(v) { prefs.edit().putBoolean(K_VIBRATE, v).apply() }

    var maxDurationSeconds: Int
        get() = prefs.getInt(K_MAX_DURATION, 60)
        set(v) { prefs.edit().putInt(K_MAX_DURATION, v.coerceIn(5, 300)).apply() }

    var fid: String?
        get() = prefs.getString(K_FID, null)
        set(v) { prefs.edit().putString(K_FID, v).commit() }

    var token: String?
        get() = prefs.getString(K_TOKEN, null)
        set(v) { prefs.edit().putString(K_TOKEN, v).commit() }

    var lastRegistrationOkMs: Long
        get() = prefs.getLong(K_LAST_REG_OK, 0L)
        set(v) { prefs.edit().putLong(K_LAST_REG_OK, v).apply() }

    var lastRegistrationError: String?
        get() = prefs.getString(K_LAST_REG_ERROR, null)
        set(v) { prefs.edit().putString(K_LAST_REG_ERROR, v).apply() }

    fun policy(): ReceiverPolicy? = enrollment()?.let {
        ReceiverPolicy(it.deviceId, it.peers, receptionEnabled, maxDurationSeconds)
    }

    private companion object {
        const val K_SERVER = "server_url"
        const val K_DEVICE = "device_id"
        const val K_SECRET = "secret_enc"
        const val K_PEERS = "peers"
        const val K_RECEPTION = "reception_enabled"
        const val K_VOLUME_FLOOR = "volume_floor_percent"
        const val K_VIBRATE = "vibrate"
        const val K_MAX_DURATION = "max_duration_seconds"
        const val K_FID = "fcm_fid"
        const val K_TOKEN = "fcm_token"
        const val K_LAST_REG_OK = "last_registration_ok_ms"
        const val K_LAST_REG_ERROR = "last_registration_error"
    }
}
