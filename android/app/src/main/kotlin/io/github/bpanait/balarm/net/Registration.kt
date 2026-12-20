package io.github.bpanait.balarm.net

import android.content.Context
import android.os.Build
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.google.android.gms.tasks.Tasks
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import io.github.bpanait.balarm.BuildConfig
import io.github.bpanait.balarm.data.LocalConfig
import java.util.concurrent.TimeUnit

/** Keeps the backend's push address for this phone current. */
object Registration {
    private const val TAG = "Balarm"
    private const val WORK_NAME = "balarm-registration"
    private const val REGISTER_WORK_NAME = "balarm-fcm-register"
    private const val REGISTER_TIMEOUT_S = 60L

    fun firebaseAvailable(context: Context): Boolean = FirebaseApp.getApps(context).isNotEmpty()

    /**
     * Ask FCM for a registration, retrying with backoff until it succeeds: right after boot,
     * or without a usable network, Google Play services cannot register yet, and a single
     * failed attempt would leave the phone unreachable. The address itself arrives in
     * BalarmMessagingService.onRegistered/onNewToken.
     */
    fun requestPushRegistration(context: Context) {
        if (!firebaseAvailable(context)) {
            Log.w(TAG, "Firebase is not configured in this build; push is unavailable")
            return
        }
        val request = OneTimeWorkRequestBuilder<PushRegistrationWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(REGISTER_WORK_NAME, ExistingWorkPolicy.REPLACE, request)
    }

    /**
     * One registration attempt (blocking). True when FCM accepted it. The Firebase Installation
     * ID flow is preferred; if it fails, a legacy registration token is requested instead, which
     * also works with Google Play services too old for the newer flow.
     */
    fun register(context: Context, attempt: Int): Boolean {
        val messaging = FirebaseMessaging.getInstance()
        try {
            Tasks.await(messaging.register(), REGISTER_TIMEOUT_S, TimeUnit.SECONDS)
            Log.i(TAG, "BALARM_FCM_REGISTER ok attempt=$attempt")
            return true
        } catch (e: Exception) {
            Log.w(TAG, "BALARM_FCM_REGISTER failed attempt=$attempt ${describe(e)}")
        }
        return try {
            val token = Tasks.await(messaging.token, REGISTER_TIMEOUT_S, TimeUnit.SECONDS)
            Log.i(TAG, "BALARM_FCM_TOKEN ok attempt=$attempt")
            onAddress(context, token = token)
            true
        } catch (e: Exception) {
            Log.w(TAG, "BALARM_FCM_TOKEN failed attempt=$attempt ${describe(e)}")
            false
        }
    }

    private fun describe(e: Exception): String {
        val cause = (e as? java.util.concurrent.ExecutionException)?.cause ?: e
        return "${cause.javaClass.simpleName}: ${cause.message}"
    }

    fun onAddress(context: Context, fid: String? = null, token: String? = null) {
        val config = LocalConfig(context)
        fid?.let { config.fid = it }
        token?.let { config.token = it }
        Log.i(TAG, "BALARM_REGISTRATION kind=${if (fid != null) "fid" else "token"}")
        scheduleUpload(context)
    }

    fun scheduleUpload(context: Context) {
        val request = OneTimeWorkRequestBuilder<RegistrationWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK_NAME, ExistingWorkPolicy.REPLACE, request)
    }

    fun upload(context: Context): Boolean {
        val config = LocalConfig(context)
        val enrollment = config.enrollment() ?: return true
        val fid = config.fid
        val token = config.token
        if (fid == null && token == null) return true
        val resp = BackendClient(enrollment).putRegistration(
            fid, token, BuildConfig.VERSION_NAME, "Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT})",
            "${Build.MANUFACTURER} ${Build.MODEL}",
        )
        return if (resp.ok) {
            config.lastRegistrationOkMs = System.currentTimeMillis()
            config.lastRegistrationError = null
            Log.i(TAG, "BALARM_REGISTRATION_UPLOADED")
            true
        } else {
            config.lastRegistrationError = "HTTP ${resp.code}"
            Log.w(TAG, "registration upload failed: HTTP ${resp.code} ${resp.body.take(200)}")
            !resp.retryable
        }
    }
}

class RegistrationWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = if (Registration.upload(applicationContext)) Result.success() else Result.retry()
}

class PushRegistrationWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result =
        if (Registration.register(applicationContext, runAttemptCount + 1)) Result.success() else Result.retry()
}
