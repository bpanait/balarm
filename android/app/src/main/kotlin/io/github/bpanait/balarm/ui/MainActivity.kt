package io.github.bpanait.balarm.ui

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import io.github.bpanait.balarm.alarm.AlarmForegroundService
import io.github.bpanait.balarm.core.EnrollmentLinkParser
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.net.Registration

/** M0 screen: enrollment, readiness checks and local controls. No sender UI yet (M1). */
class MainActivity : Activity() {
    private lateinit var checks: LinearLayout
    private lateinit var notice: TextView
    private lateinit var receptionButton: Button
    private val config by lazy { LocalConfig(this) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (16 * resources.displayMetrics.density).toInt()
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        column.addView(TextView(this).apply {
            text = "Balarm"
            textSize = 28f
            setTypeface(typeface, Typeface.BOLD)
        })
        notice = TextView(this).apply { visibility = View.GONE; setPadding(0, pad / 2, 0, pad / 2) }
        column.addView(notice)

        column.addView(button("Stop alarm") { AlarmForegroundService.dismiss(this) })
        column.addView(button("Test alarm locally") { AlarmForegroundService.startLocalTest(this) })

        column.addView(header("Readiness"))
        checks = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(checks)

        column.addView(header("Fix"))
        column.addView(button("Allow notifications") { requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1) })
        column.addView(button("Alarms & reminders access") {
            startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:$packageName")))
        })
        column.addView(button("Battery settings") {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        })
        column.addView(button("Do Not Disturb settings") { startActivity(Intent(Settings.ACTION_ZEN_MODE_PRIORITY_SETTINGS)) })
        receptionButton = button("") {
            config.receptionEnabled = !config.receptionEnabled
            refresh()
        }
        column.addView(receptionButton)
        column.addView(button("Refresh") {
            Registration.requestPushRegistration(this)
            Registration.scheduleUpload(this)
            refresh()
        })

        val scroll = ScrollView(this).apply { addView(column) }
        // Edge-to-edge is enforced for apps targeting recent SDKs: keep content clear of system bars.
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(scroll)
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun handleIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme != "balarm" || data.host != "enroll") return
        intent.data = null // do not re-prompt on rotation
        val link = EnrollmentLinkParser.parse(data.toString())
        if (link == null) {
            AlertDialog.Builder(this).setTitle("Invalid enrollment link").setPositiveButton("OK", null).show()
            return
        }
        val current = config.enrollment()
        val replacing = if (current != null) "\n\nThis replaces the current enrollment (${current.deviceId})." else ""
        AlertDialog.Builder(this)
            .setTitle("Enroll this phone?")
            .setMessage(
                "Device: ${link.deviceId}\nServer: ${link.serverUrl}\n" +
                    "May ring this phone: ${link.peers.joinToString().ifEmpty { "nobody" }}$replacing"
            )
            .setPositiveButton("Enroll") { _, _ ->
                config.saveEnrollment(link)
                Registration.requestPushRegistration(this)
                Registration.scheduleUpload(this)
                refresh()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun refresh() {
        checks.removeAllViews()
        for (check in Readiness.run(this)) {
            val mark = when (check.level) {
                Readiness.Level.OK -> "✓"
                Readiness.Level.WARN -> "!"
                Readiness.Level.FAIL -> "✗"
            }
            checks.addView(TextView(this).apply {
                text = "$mark ${check.label}: ${check.detail}"
                setPadding(0, 6, 0, 6)
            })
        }
        receptionButton.text = if (config.receptionEnabled) "Turn reception off" else "Turn reception on"
        val store = AlarmSessionStore(this)
        val message = store.volumeRecoveryNotice
        notice.visibility = if (message != null) View.VISIBLE else View.GONE
        notice.text = message
        if (message != null) notice.setOnClickListener {
            store.volumeRecoveryNotice = null
            refresh()
        }
    }

    private fun header(title: String) = TextView(this).apply {
        text = title
        textSize = 18f
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, 24, 0, 8)
    }

    private fun button(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener { onClick() }
    }
}
