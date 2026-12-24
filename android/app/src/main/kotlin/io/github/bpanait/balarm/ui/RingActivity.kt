package io.github.bpanait.balarm.ui

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import io.github.bpanait.balarm.core.SendError
import io.github.bpanait.balarm.core.SenderStatusText
import io.github.bpanait.balarm.core.SentAlarm
import io.github.bpanait.balarm.core.Tone
import io.github.bpanait.balarm.net.Ringing
import io.github.bpanait.balarm.ui.Ui.background
import io.github.bpanait.balarm.ui.Ui.button
import io.github.bpanait.balarm.ui.Ui.dp
import java.util.UUID

/**
 * Rings a paired phone and follows the request live: polls the server about once a second
 * while open, until the outcome is final or the alarm could no longer be ringing.
 */
class RingActivity : Activity() {
    private lateinit var headline: TextView
    private lateinit var detail: TextView
    private lateinit var elapsedText: TextView
    private lateinit var serverStatus: TextView
    private lateinit var againButton: Button

    private lateinit var peerId: String
    private lateinit var peerName: String
    private var key = ""
    private var startedAt = 0L // elapsedRealtime of the button press
    private var alarm: SentAlarm? = null
    private var error: SendError? = null
    private var retrying = false
    private var sending = false
    private var fetching = false
    private val handler = Handler(Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() {
            step()
            render()
            handler.postDelayed(this, TICK_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        peerId = intent.getStringExtra(EXTRA_PEER_ID) ?: return finish()
        peerName = intent.getStringExtra(EXTRA_PEER_NAME) ?: peerId

        val pad = dp(16)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        column.addView(TextView(this).apply {
            text = "Ring $peerName"
            textSize = 20f
        })
        headline = TextView(this).apply {
            textSize = 28f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(24), 0, dp(8))
        }
        column.addView(headline)
        detail = TextView(this).apply { textSize = 17f }
        column.addView(detail)
        elapsedText = TextView(this).apply { setPadding(0, dp(16), 0, 0) }
        column.addView(elapsedText)
        serverStatus = TextView(this).apply {
            textSize = 12f
            alpha = 0.6f
            setPadding(0, dp(4), 0, dp(16))
        }
        column.addView(serverStatus)
        againButton = button("Ring again") { restart() }
        column.addView(againButton)
        column.addView(button("Close") { finish() })

        val scroll = ScrollView(this).apply { addView(column) }
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(scroll)

        if (savedInstanceState != null && savedInstanceState.getString(KEY_KEY) != null) {
            key = savedInstanceState.getString(KEY_KEY)!!
            startedAt = savedInstanceState.getLong(KEY_STARTED)
            // Re-sending with the same key returns the same alarm, so recreation never rings twice.
        } else {
            key = UUID.randomUUID().toString()
            startedAt = SystemClock.elapsedRealtime()
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(KEY_KEY, key)
        outState.putLong(KEY_STARTED, startedAt)
    }

    override fun onResume() {
        super.onResume()
        handler.post(tick)
    }

    override fun onPause() {
        handler.removeCallbacks(tick)
        super.onPause()
    }

    private val elapsedMs: Long get() = SystemClock.elapsedRealtime() - startedAt

    private fun status() = SenderStatusText.describe(peerName, alarm, elapsedMs, error, retrying)

    /** Sends until the server has it (same key each time), then follows it. */
    private fun step() {
        val current = alarm
        when {
            error != null -> return
            current == null -> if (!sending) send()
            status().final || elapsedMs > followLimitMs(current) -> return
            !fetching -> fetch(current.id)
        }
    }

    private fun send() {
        sending = true
        val requestKey = key
        background({ Ringing.send(applicationContext, peerId, requestKey) }) { outcome ->
            sending = false
            if (requestKey != key) return@background // "Ring again" started a new request
            when (outcome) {
                is Ringing.Outcome.Sent -> {
                    alarm = outcome.alarm
                    retrying = false
                }
                is Ringing.Outcome.Failed -> when {
                    // No answer from the server: keep trying (same key) while a ring could still help.
                    outcome.error.httpCode == -1 && elapsedMs < SEND_RETRY_MS -> retrying = true
                    // Already ringing (this phone's earlier press, e.g.): follow that alarm instead.
                    outcome.activeAlarmId != null -> follow(outcome.activeAlarmId, outcome.error)
                    else -> error = outcome.error
                }
            }
            render()
        }
    }

    private fun follow(alarmId: String, otherwise: SendError) {
        sending = true // hold off re-sending while we look it up
        val requestKey = key
        background({ Ringing.fetch(applicationContext, alarmId) }) { existing ->
            sending = false
            if (requestKey != key) return@background
            if (existing != null) alarm = existing else error = otherwise
            render()
        }
    }

    private fun fetch(alarmId: String) {
        fetching = true
        background({ Ringing.fetch(applicationContext, alarmId) }) { latest ->
            fetching = false
            if (latest != null && latest.id == alarm?.id) alarm = latest
            render()
        }
    }

    private fun restart() {
        key = UUID.randomUUID().toString()
        startedAt = SystemClock.elapsedRealtime()
        alarm = null
        error = null
        retrying = false
        render()
    }

    private fun render() {
        val s = status()
        headline.text = s.headline
        headline.setTextColor(
            when (s.tone) {
                Tone.GOOD -> Color.rgb(0x2E, 0x7D, 0x32)
                Tone.WARN -> Color.rgb(0xB2, 0x6A, 0x00)
                Tone.BAD -> Color.rgb(0xC6, 0x28, 0x28)
                Tone.WAITING -> detail.currentTextColor
            },
        )
        val current = alarm
        val stale = !s.final && current != null && elapsedMs > followLimitMs(current)
        detail.text = if (stale) s.detail + "\n\nNo further updates came from the server." else s.detail
        val seconds = elapsedMs / 1000
        elapsedText.text = if (s.final || stale) "" else "%d:%02d since you pressed Ring".format(seconds / 60, seconds % 60)
        serverStatus.text = current?.let { "Server status: ${it.status}" } ?: ""
        againButton.visibility = if (s.canRetry || stale) View.VISIBLE else View.GONE
    }

    /** No point polling once the alarm can no longer be ringing (request lifetime + duration + slack). */
    private fun followLimitMs(a: SentAlarm): Long = (30 + a.durationSeconds + 30) * 1000L

    companion object {
        private const val EXTRA_PEER_ID = "peer_id"
        private const val EXTRA_PEER_NAME = "peer_name"
        private const val KEY_KEY = "idempotency_key"
        private const val KEY_STARTED = "started_elapsed"
        private const val TICK_MS = 1_000L
        private const val SEND_RETRY_MS = 20_000L

        fun start(context: Context, peerId: String, peerName: String) {
            context.startActivity(
                Intent(context, RingActivity::class.java)
                    .putExtra(EXTRA_PEER_ID, peerId)
                    .putExtra(EXTRA_PEER_NAME, peerName),
            )
        }
    }
}
