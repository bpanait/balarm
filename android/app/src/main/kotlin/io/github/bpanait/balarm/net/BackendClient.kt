package io.github.bpanait.balarm.net

import io.github.bpanait.balarm.data.LocalConfig
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Minimal JSON client for the Balarm API. Blocking: call off the main thread. Without a
 * credential only the invitation endpoints work (previewing and enrolling with a code).
 */
class BackendClient(private val serverUrl: String, private val credential: String?) {
    constructor(enrollment: LocalConfig.Enrollment) : this(enrollment.serverUrl, enrollment.credential)

    data class Response(val code: Int, val body: String) {
        val ok: Boolean get() = code in 200..299
        /** Worth retrying later: network trouble, server errors, throttling. */
        val retryable: Boolean get() = code == -1 || code == 408 || code == 429 || code >= 500

        fun json(): JSONObject? = try {
            JSONObject(body)
        } catch (e: org.json.JSONException) {
            null
        }

        /** The API's error code, e.g. "invalid_invitation", or null. */
        val errorCode: String?
            get() = json()?.optJSONObject("detail")?.optString("code")?.ifEmpty { null }
    }

    fun putRegistration(fid: String?, token: String?, appVersion: String, osVersion: String, model: String): Response =
        request(
            "PUT", "/devices/me/registration",
            JSONObject()
                .put("fid", fid ?: JSONObject.NULL)
                .put("token", token ?: JSONObject.NULL)
                .put("app_version", appVersion)
                .put("os_version", osVersion)
                .put("device_model", model.take(128)),
        )

    fun postEvent(alarmId: String, eventId: String, type: String, deviceTime: String, errorCode: String?, detail: String?): Response =
        request(
            "POST", "/alarms/$alarmId/events",
            JSONObject()
                .put("event_id", eventId)
                .put("type", type)
                .put("device_time", deviceTime)
                .put("error_code", errorCode ?: JSONObject.NULL)
                .put("detail", detail?.take(500) ?: JSONObject.NULL),
        )

    fun whoAmI(): Response = request("GET", "/devices/me", null)

    /** Repeating a request with the same [idempotencyKey] returns the original alarm, never a second one. */
    fun ring(recipientId: String, idempotencyKey: String): Response =
        request("POST", "/alarms", JSONObject().put("recipient_id", recipientId).put("idempotency_key", idempotencyKey))

    fun alarm(alarmId: String): Response = request("GET", "/alarms/${encode(alarmId)}", null)

    fun previewInvitation(code: String): Response =
        request("POST", "/invitations/preview", JSONObject().put("code", code))

    fun enroll(code: String, displayName: String): Response =
        request("POST", "/devices/enroll", JSONObject().put("code", code).put("display_name", displayName))

    fun acceptInvitation(code: String): Response =
        request("POST", "/invitations/accept", JSONObject().put("code", code))

    fun createInvitation(): Response = request("POST", "/invitations", JSONObject())

    fun invitationStatus(invitationId: String): Response = request("GET", "/invitations/${encode(invitationId)}", null)

    fun deletePairing(pairingId: String): Response = request("DELETE", "/pairings/${encode(pairingId)}", null)

    private fun encode(segment: String): String = java.net.URLEncoder.encode(segment, Charsets.UTF_8).replace("+", "%20")

    private fun request(method: String, path: String, body: JSONObject?): Response {
        val conn = try {
            URL(serverUrl + path).openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return Response(-1, e.javaClass.simpleName)
        }
        return try {
            conn.requestMethod = method
            conn.connectTimeout = 5_000
            conn.readTimeout = 10_000
            credential?.let { conn.setRequestProperty("Authorization", "Bearer $it") }
            conn.setRequestProperty("Accept", "application/json")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            Response(code, text)
        } catch (e: IOException) {
            Response(-1, e.javaClass.simpleName)
        } finally {
            conn.disconnect()
        }
    }
}
