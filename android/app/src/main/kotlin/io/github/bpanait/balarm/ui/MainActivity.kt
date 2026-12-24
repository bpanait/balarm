package io.github.bpanait.balarm.ui

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import io.github.bpanait.balarm.alarm.AlarmForegroundService
import io.github.bpanait.balarm.core.EnrollmentLinkParser
import io.github.bpanait.balarm.core.InviteLinks
import io.github.bpanait.balarm.core.Peer
import io.github.bpanait.balarm.data.AlarmSessionStore
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.net.Pairing
import io.github.bpanait.balarm.net.Registration
import io.github.bpanait.balarm.ui.Ui.background
import io.github.bpanait.balarm.ui.Ui.button
import io.github.bpanait.balarm.ui.Ui.dp
import io.github.bpanait.balarm.ui.Ui.header

/** Main screen: Ring buttons, who this phone is paired with, invitations, readiness checks and local controls. */
class MainActivity : Activity() {
    private lateinit var ringSection: LinearLayout
    private lateinit var people: LinearLayout
    private lateinit var inviteButton: Button
    private lateinit var checks: LinearLayout
    private lateinit var notice: TextView
    private lateinit var receivingOff: LinearLayout
    private val config by lazy { LocalConfig(this) }

    /** A balarm:// link awaiting the user's answer. Kept across recreation (rotation, config or
     *  ApplicationInfo changes), which destroys any dialog together with the old activity. */
    private var pendingLink: String? = null
    private var dialog: AlertDialog? = null

    /** Background work (pairing refresh, unpair confirmation) updates the screen as it lands. */
    private val configListener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ -> refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = dp(16)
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
        receivingOff = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(0xFF, 0xF3, 0xE0))
            setPadding(pad / 2, pad / 2, pad / 2, pad / 2)
            addView(TextView(this@MainActivity).apply {
                text = "Receiving is off: your paired phones can't ring this phone."
                setTypeface(typeface, Typeface.BOLD)
            })
            addView(button("Turn receiving on") {
                config.receptionEnabled = true
                refresh()
            })
        }
        column.addView(receivingOff)

        ringSection = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(ringSection)

        column.addView(header("People"))
        people = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(people)
        inviteButton = button("Invite someone") { startActivity(Intent(this, InviteActivity::class.java)) }
        column.addView(inviteButton)

        column.addView(header("Alarm"))
        column.addView(button("Stop alarm") { AlarmForegroundService.dismiss(this) })
        column.addView(button("Test alarm locally") { AlarmForegroundService.startLocalTest(this) })
        column.addView(button("Settings") { startActivity(Intent(this, SettingsActivity::class.java)) })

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
        column.addView(button("Refresh") {
            Registration.requestPushRegistration(this)
            Registration.scheduleUpload(this)
            Pairing.scheduleSync(this)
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

        // A recreated activity gets its original intent again: only a fresh launch reads it.
        pendingLink = if (savedInstanceState == null) linkOf(intent) else savedInstanceState.getString(KEY_PENDING_LINK)
        pendingLink?.let { openLink(it) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        linkOf(intent)?.let {
            pendingLink = it
            openLink(it)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(KEY_PENDING_LINK, pendingLink)
    }

    override fun onDestroy() {
        closeDialog()
        super.onDestroy()
    }

    override fun onResume() {
        super.onResume()
        config.registerListener(configListener)
        Pairing.scheduleSync(this)
        refresh()
    }

    override fun onPause() {
        config.unregisterListener(configListener)
        super.onPause()
    }

    private fun linkOf(intent: Intent?): String? {
        val data = intent?.data ?: return null
        return if (data.scheme == "balarm" && (data.host == "enroll" || data.host == "pair")) data.toString() else null
    }

    private fun openLink(raw: String) {
        if (Uri.parse(raw).host == "pair") openInvitation(raw) else showEnrollmentPrompt(raw)
    }

    // ---------------------------------------------------------------- dialogs

    private fun closeDialog() {
        dialog?.setOnDismissListener(null)
        dialog?.dismiss()
        dialog = null
    }

    /** Shows [builder]'s dialog; any answer, Back or an outside tap settles the pending link. */
    private fun show(builder: AlertDialog.Builder): AlertDialog {
        closeDialog()
        return builder.setOnDismissListener { pendingLink = null; dialog = null }.show().also { dialog = it }
    }

    private fun message(title: String, text: String) {
        show(AlertDialog.Builder(this).setTitle(title).setMessage(text).setPositiveButton("OK", null))
    }

    /** After the user confirmed: the link is used up whatever happens next, so don't reopen it. */
    private fun settle() {
        pendingLink = null
        closeDialog()
    }

    /** Text field for this phone's name, with the dialog's positive button enabled only when non-blank. */
    private fun nameField(): EditText = EditText(this).apply {
        hint = "Name for this phone, e.g. Sam's phone"
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
        filters = arrayOf(InputFilter.LengthFilter(40))
        isSingleLine = true
    }

    private fun withName(message: String, field: EditText): View = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(24), dp(8), dp(24), 0)
        addView(TextView(context).apply { text = message; setPadding(0, 0, 0, dp(12)) })
        addView(field)
    }

    private fun requireName(dialog: AlertDialog, field: EditText) {
        val button = dialog.getButton(AlertDialog.BUTTON_POSITIVE)
        button.isEnabled = field.text.isNotBlank()
        field.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                button.isEnabled = !s.isNullOrBlank()
            }
        })
        field.requestFocus()
        dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
    }

    // ---------------------------------------------------------------- invitations

    private fun openInvitation(raw: String) {
        val link = InviteLinks.parse(raw)
        if (link == null) {
            message("Invalid invitation", "This link is damaged or not a Balarm invitation. Ask for a new one.")
            return
        }
        show(AlertDialog.Builder(this).setTitle("Opening invitation…").setMessage("Checking with ${host(link.serverUrl)}"))
        background({ Pairing.preview(link) }) { result ->
            if (pendingLink != raw) return@background // replaced by a newer link or dismissed
            when (result) {
                is Pairing.Result.Failed -> message("Can't use this invitation", result.message)
                is Pairing.Result.Ok -> confirmInvitation(result.value)
            }
        }
    }

    private fun confirmInvitation(preview: Pairing.Preview) {
        val current = config.enrollment()
        val sameServer = current != null && current.serverUrl == preview.link.serverUrl
        val inviter = preview.inviterName ?: "someone"
        if (preview.isPairing && sameServer) {
            show(
                AlertDialog.Builder(this)
                    .setTitle("Pair with $inviter?")
                    .setMessage(
                        "$inviter will be able to ring this phone, and you'll be able to ring theirs. " +
                            "Either of you can unpair at any time.",
                    )
                    .setPositiveButton("Pair") { _, _ -> accept(preview) }
                    .setNegativeButton("Cancel", null),
            )
            return
        }
        // Setting this phone up (again): a new identity on that server.
        val field = nameField()
        val title: String
        val text: String
        if (preview.isPairing) {
            title = "Set up Balarm with $inviter?"
            text = "$inviter will be able to ring this phone, and you'll be able to ring theirs. " +
                "Either of you can unpair at any time."
        } else {
            title = "Set up Balarm?"
            text = "This phone will use ${host(preview.link.serverUrl)}. Next, invite the other phone from the People section."
        }
        val replacing = when {
            current == null -> ""
            else -> {
                val names = config.peers().joinToString { it.name }
                "\n\nThis replaces this phone's current setup" + (if (names.isNotEmpty()) " and ends its pairing with $names." else ".")
            }
        }
        val d = show(
            AlertDialog.Builder(this)
                .setTitle(title)
                .setView(withName(text + replacing, field))
                .setPositiveButton("Set up") { _, _ -> enroll(preview, field.text.toString()) }
                .setNegativeButton("Cancel", null),
        )
        requireName(d, field)
    }

    private fun accept(preview: Pairing.Preview) {
        settle()
        background({ Pairing.accept(applicationContext, preview.link) }) { result ->
            when (result) {
                is Pairing.Result.Ok -> toast("Paired with ${result.value.name}")
                is Pairing.Result.Failed -> message("Couldn't pair", result.message)
            }
            refresh()
        }
    }

    private fun enroll(preview: Pairing.Preview, name: String) {
        settle()
        background({ Pairing.enroll(applicationContext, preview.link, name.trim()) }) { result ->
            when (result) {
                is Pairing.Result.Ok -> toast(
                    if (result.value.isEmpty()) "This phone is set up" else "Paired with ${result.value.joinToString { it.name }}",
                )
                is Pairing.Result.Failed -> message("Couldn't set up this phone", result.message)
            }
            refresh()
        }
    }

    private fun confirmUnpair(peer: Peer) {
        AlertDialog.Builder(this)
            .setTitle("Unpair from ${peer.name}?")
            .setMessage("Neither of you will be able to ring the other until you pair again with a new invitation.")
            .setPositiveButton("Unpair") { _, _ ->
                Pairing.unpair(applicationContext, peer)
                refresh()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ---------------------------------------------------------------- admin enrollment links (M0, E2E)

    private fun showEnrollmentPrompt(raw: String) {
        val link = EnrollmentLinkParser.parse(raw)
        val builder = if (link == null) {
            AlertDialog.Builder(this).setTitle("Invalid enrollment link").setPositiveButton("OK", null)
        } else {
            val current = config.enrollment()
            val replacing = if (current != null) "\n\nThis replaces the current enrollment (${current.deviceId})." else ""
            AlertDialog.Builder(this)
                .setTitle("Enroll this phone?")
                .setMessage(
                    "Device: ${link.deviceId}\nServer: ${link.serverUrl}\n" +
                        "May ring this phone: ${link.peers.joinToString().ifEmpty { "nobody" }}$replacing",
                )
                .setPositiveButton("Enroll") { _, _ ->
                    config.saveEnrollment(link)
                    Registration.requestPushRegistration(this)
                    Registration.scheduleUpload(this)
                    Pairing.scheduleSync(this)
                    refresh()
                }
                .setNegativeButton("Cancel", null)
        }
        show(builder)
    }

    // ---------------------------------------------------------------- screen

    private fun refresh() {
        refreshRing()
        refreshPeople()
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
        receivingOff.visibility = if (config.enrollment() != null && !config.receptionEnabled) View.VISIBLE else View.GONE
        val store = AlarmSessionStore(this)
        val message = store.volumeRecoveryNotice
        notice.visibility = if (message != null) View.VISIBLE else View.GONE
        notice.text = message
        if (message != null) notice.setOnClickListener {
            store.volumeRecoveryNotice = null
            refresh()
        }
    }

    /** One big hold-to-ring button per paired phone that this phone may ring. */
    private fun refreshRing() {
        ringSection.removeAllViews()
        if (config.enrollment() == null) return
        val unpairing = config.unpairing
        val peers = config.peers().filter { it.pairingId == null || it.pairingId !in unpairing }
        if (peers.isEmpty()) return
        ringSection.addView(header("Ring"))
        val hint = TextView(this).apply {
            text = "Press and hold for a second."
            setPadding(0, 0, 0, dp(8))
        }
        for (peer in peers) {
            val ring = HoldButton(
                this,
                "Ring ${peer.name}",
                onFire = { RingActivity.start(this, peer.id, peer.name) },
                onTooShort = { hint.text = "Keep holding to ring ${peer.name}." },
                onConfirmRequest = { confirmRing(peer) },
            )
            ringSection.addView(
                ring,
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                    .apply { bottomMargin = dp(8) },
            )
        }
        ringSection.addView(hint)
    }

    private fun confirmRing(peer: Peer) {
        AlertDialog.Builder(this)
            .setTitle("Ring ${peer.name}?")
            .setMessage("Its alarm will sound, even if the phone is silenced.")
            .setPositiveButton("Ring") { _, _ -> RingActivity.start(this, peer.id, peer.name) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun refreshPeople() {
        people.removeAllViews()
        val enrolled = config.enrollment() != null
        inviteButton.visibility = if (enrolled) View.VISIBLE else View.GONE
        if (!enrolled) {
            people.addView(TextView(this).apply {
                text = "To start, open a setup link from your Balarm server, or an invitation from someone who uses Balarm."
            })
            return
        }
        people.addView(TextView(this).apply {
            text = "This phone: ${config.displayName}"
            setPadding(0, 0, 0, dp(8))
        })
        val peers = config.peers()
        val unpairing = config.unpairing
        if (peers.isEmpty()) {
            people.addView(TextView(this).apply { text = "Not paired with anyone yet." })
        }
        for (peer in peers) {
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = android.view.Gravity.CENTER_VERTICAL
            }
            val leaving = peer.pairingId != null && peer.pairingId in unpairing
            row.addView(
                TextView(this).apply {
                    text = if (leaving) "${peer.name} (unpaired here; telling the server…)" else peer.name
                    textSize = 16f
                },
                LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f),
            )
            if (!leaving && peer.pairingId != null) {
                row.addView(button("Unpair") { confirmUnpair(peer) }.apply { contentDescription = "Unpair ${peer.name}" })
            }
            people.addView(row)
        }
    }

    private fun toast(text: String) = Toast.makeText(applicationContext, text, Toast.LENGTH_LONG).show()

    private fun host(serverUrl: String): String = Uri.parse(serverUrl).host ?: serverUrl

    private companion object {
        const val KEY_PENDING_LINK = "pending_link"
    }
}
