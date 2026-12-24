package io.github.bpanait.balarm.ui

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import io.github.bpanait.balarm.net.Pairing
import io.github.bpanait.balarm.ui.Ui.background
import io.github.bpanait.balarm.ui.Ui.button
import io.github.bpanait.balarm.ui.Ui.dp

/**
 * Shows a one-time invitation as a QR code and a shareable link, and waits for the other person
 * to accept it. Each new invitation replaces the previous one on the server.
 */
class InviteActivity : Activity() {
    private lateinit var qr: ImageView
    private lateinit var linkText: TextView
    private lateinit var status: TextView
    private lateinit var shareButton: Button
    private lateinit var newButton: Button

    private var invite: Pairing.Invite? = null
    /** SystemClock.elapsedRealtime() when the invitation stops working. */
    private var expiresAtElapsed = 0L
    private var outcome: String? = null // "accepted:<name>", "expired", "cancelled" or null while open
    private var polling = false
    private val handler = Handler(Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() {
            poll()
            render()
            handler.postDelayed(this, POLL_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = dp(16)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        column.addView(TextView(this).apply {
            text = "Invite someone"
            textSize = 24f
            setTypeface(typeface, Typeface.BOLD)
        })
        column.addView(TextView(this).apply {
            text = "On their phone, they scan this code with the camera, or open the link you send them. " +
                "Once they accept, each of you can ring the other. The invitation works once, for 10 minutes."
            setPadding(0, dp(8), 0, dp(8))
        })
        qr = ImageView(this).apply {
            adjustViewBounds = true
            contentDescription = "Invitation QR code"
            setBackgroundColor(Color.WHITE)
        }
        column.addView(qr, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        linkText = TextView(this).apply {
            setTextIsSelectable(true)
            textSize = 12f
            setPadding(0, dp(8), 0, dp(8))
        }
        column.addView(linkText)
        status = TextView(this).apply {
            textSize = 16f
            setPadding(0, dp(8), 0, dp(8))
        }
        column.addView(status)
        shareButton = button("Share link") { share() }
        column.addView(shareButton)
        newButton = button("New invitation") { create() }
        column.addView(newButton)
        column.addView(button("Done") { finish() })

        val scroll = ScrollView(this).apply { addView(column) }
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(scroll)

        val saved = savedInstanceState?.getString(KEY_ID)
        if (saved != null) {
            invite = Pairing.Invite(
                saved,
                savedInstanceState.getString(KEY_CODE).orEmpty(),
                savedInstanceState.getString(KEY_LINK).orEmpty(),
                savedInstanceState.getInt(KEY_TTL),
            )
            expiresAtElapsed = savedInstanceState.getLong(KEY_EXPIRES)
            outcome = savedInstanceState.getString(KEY_OUTCOME)
            showInvite()
        } else {
            create()
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        invite?.let {
            outState.putString(KEY_ID, it.id)
            outState.putString(KEY_CODE, it.code)
            outState.putString(KEY_LINK, it.link)
            outState.putInt(KEY_TTL, it.ttlSeconds)
            outState.putLong(KEY_EXPIRES, expiresAtElapsed)
            outState.putString(KEY_OUTCOME, outcome)
        }
    }

    override fun onResume() {
        super.onResume()
        handler.post(tick)
    }

    override fun onPause() {
        handler.removeCallbacks(tick)
        super.onPause()
    }

    private fun create() {
        invite = null
        outcome = null
        qr.setImageDrawable(null)
        linkText.text = ""
        status.text = "Creating invitation…"
        shareButton.visibility = View.GONE
        newButton.visibility = View.GONE
        background({ Pairing.createInvite(applicationContext) }) { result ->
            when (result) {
                is Pairing.Result.Ok -> {
                    invite = result.value
                    expiresAtElapsed = SystemClock.elapsedRealtime() + result.value.ttlSeconds * 1000L
                    showInvite()
                }
                is Pairing.Result.Failed -> {
                    status.text = result.message
                    newButton.visibility = View.VISIBLE
                }
            }
        }
    }

    private fun showInvite() {
        val inv = invite ?: return
        val side = minOf(resources.displayMetrics.widthPixels - dp(32), dp(320))
        qr.setImageBitmap(qrBitmap(inv.link, side))
        linkText.text = inv.link
        render()
    }

    private fun poll() {
        val inv = invite ?: return
        if (outcome != null || polling) return
        polling = true
        background({ Pairing.inviteStatus(applicationContext, inv.id) }) { result ->
            polling = false
            if (invite?.id != inv.id || result !is Pairing.Result.Ok) return@background
            when (result.value.status) {
                "accepted" -> {
                    outcome = "accepted:" + (result.value.acceptedName ?: "them")
                    Pairing.scheduleSync(applicationContext)
                }
                "expired", "cancelled" -> outcome = result.value.status
            }
            render()
        }
    }

    private fun render() {
        val inv = invite ?: return
        val left = ((expiresAtElapsed - SystemClock.elapsedRealtime()) / 1000).coerceAtLeast(0)
        val done = outcome
        val open = done == null && left > 0
        qr.visibility = if (open) View.VISIBLE else View.GONE
        linkText.visibility = if (open) View.VISIBLE else View.GONE
        shareButton.visibility = if (open) View.VISIBLE else View.GONE
        newButton.visibility = if (open) View.GONE else View.VISIBLE
        status.text = when {
            done != null && done.startsWith("accepted:") -> "✓ Paired with ${done.removePrefix("accepted:")}"
            done == "cancelled" -> "This invitation was replaced by a newer one."
            !open -> "This invitation has expired."
            else -> "Waiting for them to accept… (%d:%02d left)".format(left / 60, left % 60)
        }
        if (inv.link.isEmpty()) status.text = "Creating invitation…"
    }

    private fun share() {
        val inv = invite ?: return
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "text/plain"
            putExtra(Intent.EXTRA_TEXT, "Pair your phone with mine in Balarm (works once, for 10 minutes):\n${inv.link}")
        }
        startActivity(Intent.createChooser(send, "Send invitation"))
    }

    private fun qrBitmap(text: String, side: Int): Bitmap {
        val hints = mapOf(EncodeHintType.MARGIN to 2, EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M)
        val matrix = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, side, side, hints)
        val pixels = IntArray(matrix.width * matrix.height) { i ->
            if (matrix.get(i % matrix.width, i / matrix.width)) Color.BLACK else Color.WHITE
        }
        return Bitmap.createBitmap(pixels, matrix.width, matrix.height, Bitmap.Config.ARGB_8888)
    }

    private companion object {
        const val POLL_MS = 2_000L
        const val KEY_ID = "invite_id"
        const val KEY_CODE = "invite_code"
        const val KEY_LINK = "invite_link"
        const val KEY_TTL = "invite_ttl"
        const val KEY_EXPIRES = "invite_expires_elapsed"
        const val KEY_OUTCOME = "invite_outcome"
    }
}
