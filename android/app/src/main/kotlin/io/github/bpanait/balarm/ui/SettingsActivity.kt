package io.github.bpanait.balarm.ui

import android.app.Activity
import android.os.Bundle
import android.view.WindowInsets
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import io.github.bpanait.balarm.alarm.AlarmForegroundService
import io.github.bpanait.balarm.data.LocalConfig
import io.github.bpanait.balarm.ui.Ui.button
import io.github.bpanait.balarm.ui.Ui.dp
import io.github.bpanait.balarm.ui.Ui.header

/**
 * How this phone rings when someone rings it. All of it is local: the sender can't change it,
 * and a phone with receiving off stays off whatever it is sent.
 */
class SettingsActivity : Activity() {
    private lateinit var config: LocalConfig

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        config = LocalConfig(this)
        title = "Settings"
        val pad = dp(16)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }

        column.addView(header("Receiving"))
        column.addView(switch("Receive alarms", config.receptionEnabled) { config.receptionEnabled = it })
        column.addView(note("When off, your paired phones can't ring this phone. They're told that receiving is off."))

        column.addView(header("Loudness"))
        column.addView(note("While ringing, Balarm turns the alarm volume up to at least this level, then puts it back. A louder setting of your own is left alone."))
        column.addView(choices(LOUDNESS, config.volumeFloorPercent) { config.volumeFloorPercent = it })
        column.addView(switch("Vibrate while ringing", config.vibrate) { config.vibrate = it })

        column.addView(header("Ring for at most"))
        column.addView(note("Stops by itself after this long if nobody dismisses it."))
        column.addView(choices(DURATIONS, config.maxDurationSeconds) { config.maxDurationSeconds = it })

        column.addView(header("Try it"))
        column.addView(note("Plays the alarm on this phone for 10 seconds at this loudness. Stop it from the notification or the main screen."))
        column.addView(button("Test alarm locally") { AlarmForegroundService.startLocalTest(this) })

        val scroll = ScrollView(this).apply { addView(column) }
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(scroll)
    }

    private fun note(text: String) = TextView(this).apply {
        this.text = text
        alpha = 0.75f
        setPadding(0, 0, 0, dp(8))
    }

    @Suppress("DEPRECATION") // android.widget.Switch: the framework switch, no AppCompat in this app
    private fun switch(label: String, checked: Boolean, onChange: (Boolean) -> Unit) = Switch(this).apply {
        text = label
        textSize = 17f
        isChecked = checked
        minHeight = dp(48)
        setOnCheckedChangeListener { _, on -> onChange(on) }
    }

    /** One radio button per (label, value); the current value is selected, else the nearest below it. */
    private fun choices(options: List<Pair<String, Int>>, current: Int, onChoose: (Int) -> Unit) = RadioGroup(this).apply {
        val selected = options.lastOrNull { it.second <= current } ?: options.first()
        for ((label, value) in options) {
            val radio = RadioButton(this@SettingsActivity).apply {
                id = android.view.View.generateViewId()
                text = label
                textSize = 17f
                minHeight = dp(48)
            }
            addView(radio)
            if (value == selected.second) check(radio.id)
            radio.setOnCheckedChangeListener { _, on -> if (on) onChoose(value) }
        }
    }

    companion object {
        val LOUDNESS = listOf("Low (25%)" to 25, "Medium (50%)" to 50, "Loud (80%)" to 80, "Full (100%)" to 100)
        val DURATIONS = listOf("30 seconds" to 30, "1 minute" to 60, "2 minutes" to 120)
    }
}
