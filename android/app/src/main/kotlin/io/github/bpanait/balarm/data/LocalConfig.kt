package io.github.bpanait.balarm.data

import android.content.Context
import android.content.SharedPreferences
import io.github.bpanait.balarm.core.EnrollmentLink
import io.github.bpanait.balarm.core.Peer
import io.github.bpanait.balarm.core.PeerRules
import io.github.bpanait.balarm.core.ReceiverPolicy
import org.json.JSONArray
import org.json.JSONObject

/** Local settings and enrollment. The credential is stored encrypted via [SecretBox]. */
class LocalConfig(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("balarm_config", Context.MODE_PRIVATE)

    data class Enrollment(val serverUrl: String, val deviceId: String, val secret: String) {
        val credential: String get() = "$deviceId.$secret"
    }

    /** Listeners are called on the main thread. The caller must keep a reference to [listener]. */
    fun registerListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) =
        prefs.registerOnSharedPreferenceChangeListener(listener)

    fun unregisterListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) =
        prefs.unregisterOnSharedPreferenceChangeListener(listener)

    fun enrollment(): Enrollment? {
        val server = prefs.getString(K_SERVER, null) ?: return null
        val device = prefs.getString(K_DEVICE, null) ?: return null
        val secret = prefs.getString(K_SECRET, null)?.let(SecretBox::decrypt) ?: return null
        return Enrollment(server, device, secret)
    }

    /** From an admin link (`balarm-admin create-device`): peers are known by ID only until the first sync. */
    fun saveEnrollment(link: EnrollmentLink) =
        saveEnrollment(link.serverUrl, link.deviceId, link.secret, link.deviceId, link.peers.sorted().map { Peer(it, it, null) })

    /** A fresh identity: forgets everything tied to the previous one. */
    fun saveEnrollment(serverUrl: String, deviceId: String, secret: String, displayName: String, peers: List<Peer>) {
        prefs.edit()
            .putString(K_SERVER, serverUrl)
            .putString(K_DEVICE, deviceId)
            .putString(K_SECRET, SecretBox.encrypt(secret))
            .putString(K_NAME, displayName)
            .putString(K_PEERS_JSON, encodePeers(peers))
            .remove(K_PEERS)
            .remove(K_UNPAIRING)
            .remove(K_LAST_REG_OK)
            .remove(K_LAST_REG_ERROR)
            .remove(K_LAST_SYNC_OK)
            .remove(K_SYNC_ERROR)
            .commit()
    }

    /** This phone's name as others see it. */
    val displayName: String?
        get() = prefs.getString(K_NAME, null) ?: prefs.getString(K_DEVICE, null)

    fun peers(): List<Peer> {
        prefs.getString(K_PEERS_JSON, null)?.let { return decodePeers(it) }
        // Enrolled by an M0 build: IDs only.
        return prefs.getStringSet(K_PEERS, emptySet()).orEmpty().sorted().map { Peer(it, it, null) }
    }

    /** Pairing IDs the user unpaired here that the server has not confirmed yet. */
    val unpairing: Set<String>
        get() = prefs.getStringSet(K_UNPAIRING, emptySet()).orEmpty().toSet()

    @Synchronized
    fun markUnpairing(pairingId: String) {
        prefs.edit().putStringSet(K_UNPAIRING, unpairing + pairingId).commit()
    }

    /** The server confirmed (or no longer knows) the pairing: forget it entirely. */
    @Synchronized
    fun finishUnpairing(pairingId: String) {
        prefs.edit()
            .putStringSet(K_UNPAIRING, unpairing - pairingId)
            .putString(K_PEERS_JSON, encodePeers(peers().filter { it.pairingId != pairingId }))
            .commit()
    }

    /** Applies the server's list (see [PeerRules.reconcile]). */
    @Synchronized
    fun applyServerPeers(serverPeers: List<Peer>, displayName: String?) {
        val (peers, stillUnpairing) = PeerRules.reconcile(serverPeers, unpairing)
        val edit = prefs.edit()
            .putString(K_PEERS_JSON, encodePeers(peers))
            .putStringSet(K_UNPAIRING, stillUnpairing)
            .putLong(K_LAST_SYNC_OK, System.currentTimeMillis())
            .remove(K_SYNC_ERROR)
        displayName?.let { edit.putString(K_NAME, it) }
        edit.commit()
    }

    var lastSyncOkMs: Long
        get() = prefs.getLong(K_LAST_SYNC_OK, 0L)
        set(v) { prefs.edit().putLong(K_LAST_SYNC_OK, v).apply() }

    /** Why the last pairing refresh failed, e.g. "removed" when the server no longer accepts this phone. */
    var syncError: String?
        get() = prefs.getString(K_SYNC_ERROR, null)
        set(v) { prefs.edit().putString(K_SYNC_ERROR, v).apply() }

    var receptionEnabled: Boolean
        get() = prefs.getBoolean(K_RECEPTION, true)
        set(v) { prefs.edit().putBoolean(K_RECEPTION, v).commit() }

    /** Minimum alarm-stream volume while ringing, as a percentage of maximum. */
    var volumeFloorPercent: Int
        get() = prefs.getInt(K_VOLUME_FLOOR, 80)
        set(v) { prefs.edit().putInt(K_VOLUME_FLOOR, v.coerceIn(0, 100)).apply() }

    /** Off unless chosen (the design makes vibration opt-in). */
    var vibrate: Boolean
        get() = prefs.getBoolean(K_VIBRATE, false)
        set(v) { prefs.edit().putBoolean(K_VIBRATE, v).apply() }

    /** The longest this phone rings for one alarm, whatever the sender asks for. */
    var maxDurationSeconds: Int
        get() = prefs.getInt(K_MAX_DURATION, DEFAULT_MAX_DURATION)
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
        ReceiverPolicy(it.deviceId, PeerRules.authorizedSenders(peers(), unpairing), receptionEnabled, maxDurationSeconds)
    }

    private companion object {
        const val K_SERVER = "server_url"
        const val K_DEVICE = "device_id"
        const val K_SECRET = "secret_enc"
        const val K_NAME = "display_name"
        const val K_PEERS = "peers" // M0: a set of IDs
        const val K_PEERS_JSON = "peers_json"
        const val K_UNPAIRING = "unpairing_pairing_ids"
        const val K_LAST_SYNC_OK = "last_sync_ok_ms"
        const val K_SYNC_ERROR = "sync_error"
        const val K_RECEPTION = "reception_enabled"
        const val DEFAULT_MAX_DURATION = 60
        const val K_VOLUME_FLOOR = "volume_floor_percent"
        const val K_VIBRATE = "vibrate"
        const val K_MAX_DURATION = "max_duration_seconds"
        const val K_FID = "fcm_fid"
        const val K_TOKEN = "fcm_token"
        const val K_LAST_REG_OK = "last_registration_ok_ms"
        const val K_LAST_REG_ERROR = "last_registration_error"

        fun encodePeers(peers: List<Peer>): String = JSONArray().apply {
            peers.forEach { put(JSONObject().put("id", it.id).put("name", it.name).put("pairing_id", it.pairingId ?: JSONObject.NULL)) }
        }.toString()

        fun decodePeers(json: String): List<Peer> = try {
            val array = JSONArray(json)
            (0 until array.length()).map { i ->
                val o = array.getJSONObject(i)
                val pairingId = if (o.isNull("pairing_id")) null else o.optString("pairing_id").ifEmpty { null }
                Peer(o.getString("id"), o.optString("name", o.getString("id")), pairingId)
            }
        } catch (e: org.json.JSONException) {
            emptyList()
        }
    }
}
