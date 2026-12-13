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
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import io.github.bpanait.balarm.BuildConfig
import io.github.bpanait.balarm.data.LocalConfig
import java.util.concurrent.TimeUnit

/** Keeps the backend's push address for this phone current. */
object Registration {
    private const val TAG = "Balarm"
    private const val WORK_NAME = "balarm-registration"

    fun firebaseAvailable(context: Context): Boolean = FirebaseApp.getApps(context).isNotEmpty()

    /** Ask FCM for a registration; the result arrives in BalarmMessagingService.onRegistered/onNewToken. */
    fun requestPushRegistration(context: Context) {
        if (!firebaseAvailable(context)) {
            Log.w(TAG, "Firebase is not configured in this build; push is unavailable")
            return
        }
        FirebaseMessaging.getInstance().register()
            .addOnFailureListener { Log.w(TAG, "FCM register() failed: ${it.javaClass.simpleName}: ${it.message}") }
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
