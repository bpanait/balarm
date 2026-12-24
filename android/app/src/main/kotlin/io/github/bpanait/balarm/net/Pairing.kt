package io.github.bpanait.balarm.net

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import io.github.bpanait.balarm.core.InviteLink
import io.github.bpanait.balarm.core.InviteLinks
import io.github.bpanait.balarm.core.Peer
import io.github.bpanait.balarm.data.LocalConfig
import org.json.JSONArray
import java.util.concurrent.TimeUnit

/**
 * Invitations, pairing and unpairing. Blocking calls: run them off the main thread.
 * The server decides who is paired; a local Unpair takes effect here at once and is
 * retried in the background until the server confirms it.
 */
object Pairing {
    private const val TAG = "Balarm"
    private const val SYNC_WORK = "balarm-peer-sync"
    private const val UNPAIR_WORK_PREFIX = "balarm-unpair-"

    sealed interface Result<out T> {
        data class Ok<T>(val value: T) : Result<T>
        /** [message] is written for the person holding the phone. */
        data class Failed(val message: String, val code: String? = null) : Result<Nothing>
    }

    data class Preview(val link: InviteLink, val kind: String, val inviterName: String?) {
        val isPairing: Boolean get() = kind == "pair"
    }

    data class Invite(val id: String, val code: String, val link: String, val ttlSeconds: Int)

    data class InviteStatus(val status: String, val acceptedName: String?)

    // ---------------------------------------------------------------- opening an invitation

    fun preview(link: InviteLink): Result<Preview> {
        val resp = BackendClient(link.serverUrl, null).previewInvitation(link.code)
        val json = resp.json()
        if (!resp.ok || json == null) return failure(resp)
        return Result.Ok(Preview(link, json.optString("kind"), json.optString("inviter_name").takeIf { !json.isNull("inviter_name") && it.isNotEmpty() }))
    }

    /** Sets this phone up with the invitation (new identity), pairing it with the inviter if any. */
    fun enroll(context: Context, link: InviteLink, displayName: String): Result<List<Peer>> {
        val resp = BackendClient(link.serverUrl, null).enroll(link.code, displayName)
        val json = resp.json()
        if (!resp.ok || json == null) return failure(resp)
        val deviceId = json.getString("device_id")
        val secret = json.getString("credential").substringAfter("$deviceId.", "")
        if (secret.isEmpty()) return Result.Failed("The server's answer was not understood.")
        val peers = parsePeers(json.optJSONArray("peers"))
        LocalConfig(context).saveEnrollment(link.serverUrl, deviceId, secret, json.optString("display_name", displayName), peers)
        Log.i(TAG, "BALARM_ENROLLED device=$deviceId peers=${peers.size}")
        Registration.requestPushRegistration(context)
        Registration.scheduleUpload(context)
        return Result.Ok(peers)
    }

    /** This (already set up) phone accepts a pairing invitation. Returns the new peer. */
    fun accept(context: Context, link: InviteLink): Result<Peer> {
        val config = LocalConfig(context)
        val enrollment = config.enrollment() ?: return Result.Failed("This phone is not set up yet.")
        val resp = BackendClient(enrollment).acceptInvitation(link.code)
        val json = resp.json()
        if (!resp.ok || json == null) return failure(resp)
        val peerJson = json.getJSONObject("peer")
        val peer = Peer(peerJson.getString("id"), peerJson.optString("display_name"), json.optString("pairing_id"))
        config.applyServerPeers(parsePeers(json.optJSONArray("peers")), null)
        Log.i(TAG, "BALARM_PAIRED peer=${peer.id}")
        return Result.Ok(peer)
    }

    // ---------------------------------------------------------------- inviting

    fun createInvite(context: Context): Result<Invite> {
        val enrollment = LocalConfig(context).enrollment() ?: return Result.Failed("This phone is not set up yet.")
        val resp = BackendClient(enrollment).createInvitation()
        val json = resp.json()
        if (!resp.ok || json == null) return failure(resp)
        val code = json.getString("code")
        return Result.Ok(
            Invite(json.getString("id"), code, InviteLinks.shareable(enrollment.serverUrl, code), json.optInt("ttl_seconds", 600)),
        )
    }

    fun inviteStatus(context: Context, invitationId: String): Result<InviteStatus> {
        val enrollment = LocalConfig(context).enrollment() ?: return Result.Failed("This phone is not set up yet.")
        val resp = BackendClient(enrollment).invitationStatus(invitationId)
        val json = resp.json()
        if (!resp.ok || json == null) return failure(resp)
        val accepted = json.optJSONObject("accepted_by")
        return Result.Ok(InviteStatus(json.optString("status"), accepted?.optString("display_name")))
    }

    // ---------------------------------------------------------------- unpairing

    /** Stops accepting alarms from [peer] now, then tells the server (retrying until it hears). */
    fun unpair(context: Context, peer: Peer) {
        val pairingId = peer.pairingId ?: return
        LocalConfig(context).markUnpairing(pairingId)
        Log.i(TAG, "BALARM_UNPAIR_LOCAL peer=${peer.id} pairing=$pairingId")
        val request = OneTimeWorkRequestBuilder<UnpairWorker>()
            .setInputData(workDataOf(UnpairWorker.KEY_PAIRING_ID to pairingId))
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(UNPAIR_WORK_PREFIX + pairingId, ExistingWorkPolicy.KEEP, request)
    }

    /** One attempt; true when finished (confirmed, already gone, or pointless to retry). */
    fun sendUnpair(context: Context, pairingId: String): Boolean {
        val config = LocalConfig(context)
        val enrollment = config.enrollment() ?: return true
        val resp = BackendClient(enrollment).deletePairing(pairingId)
        return when {
            resp.ok || resp.code == 404 -> {
                config.finishUnpairing(pairingId)
                Log.i(TAG, "BALARM_UNPAIR_CONFIRMED pairing=$pairingId")
                true
            }
            // The server no longer accepts this phone: keep refusing that peer locally, stop retrying.
            resp.code == 401 -> true
            else -> !resp.retryable
        }
    }

    // ---------------------------------------------------------------- refreshing the list

    /** Fetch the pairing list soon: on app start, after a "sync" push, after a pairing change. */
    fun scheduleSync(context: Context) {
        if (LocalConfig(context).enrollment() == null) return
        val request = OneTimeWorkRequestBuilder<PeerSyncWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(SYNC_WORK, ExistingWorkPolicy.REPLACE, request)
    }

    /** One refresh; true when finished, false to retry later. */
    fun syncNow(context: Context): Boolean {
        val config = LocalConfig(context)
        val enrollment = config.enrollment() ?: return true
        val resp = BackendClient(enrollment).whoAmI()
        val json = resp.json()
        if (resp.ok && json != null) {
            val peers = parsePeers(json.optJSONArray("peers"))
            config.applyServerPeers(peers, json.optString("display_name").ifEmpty { null })
            Log.i(TAG, "BALARM_PEERS_SYNCED peers=${peers.joinToString(",") { it.id }}")
            return true
        }
        config.syncError = if (resp.code == 401) "removed" else "HTTP ${resp.code}"
        Log.w(TAG, "pairing refresh failed: HTTP ${resp.code}")
        return resp.code == 401 || !resp.retryable
    }

    private fun parsePeers(array: JSONArray?): List<Peer> {
        if (array == null) return emptyList()
        return (0 until array.length()).map { i ->
            val o = array.getJSONObject(i)
            Peer(o.getString("id"), o.optString("display_name", o.getString("id")), o.optString("pairing_id").ifEmpty { null })
        }
    }

    private fun failure(resp: BackendClient.Response): Result.Failed {
        val code = resp.errorCode
        val message = when {
            resp.code == -1 -> "Couldn't reach the Balarm server. Check the internet connection and try again."
            code == "invalid_invitation" ->
                "This invitation can't be used. Each one works once, for 10 minutes, and a newer invitation " +
                    "replaces an older one. Ask for a new one."
            code == "self_pairing" -> "This is your own invitation. Open it on the other phone."
            code == "setup_invitation" -> "This link sets up a new phone; it can't pair this one."
            code == "too_many_peers" -> "One of the phones is already paired with the most people allowed."
            code == "invalid_display_name" -> "Choose a name of 1 to 40 characters."
            resp.code == 401 -> "The server no longer accepts this phone. Set it up again with a new setup link."
            resp.code == 422 -> "That link is damaged. Ask for a new one."
            else -> "The Balarm server answered with an error (HTTP ${resp.code}). Try again later."
        }
        return Result.Failed(message, code)
    }
}

class PeerSyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = if (Pairing.syncNow(applicationContext)) Result.success() else Result.retry()
}

class UnpairWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val pairingId = inputData.getString(KEY_PAIRING_ID) ?: return Result.success()
        return if (Pairing.sendUnpair(applicationContext, pairingId)) Result.success() else Result.retry()
    }

    companion object {
        const val KEY_PAIRING_ID = "pairing_id"
    }
}
