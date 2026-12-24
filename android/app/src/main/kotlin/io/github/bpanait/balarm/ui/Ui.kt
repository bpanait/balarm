package io.github.bpanait.balarm.ui

import android.app.Activity
import android.graphics.Typeface
import android.widget.Button
import android.widget.TextView
import java.util.concurrent.Executors

/** Small helpers shared by the app's screens (plain views; no UI toolkit dependency). */
internal object Ui {
    /** Network calls for screens. One thread: user actions run in the order they were made. */
    private val io = Executors.newSingleThreadExecutor { r -> Thread(r, "balarm-ui-io").apply { isDaemon = true } }

    /** Runs [work] off the main thread, then [done] on it if the screen is still there. */
    fun <T> Activity.background(work: () -> T, done: (T) -> Unit) {
        io.execute {
            val result = work()
            runOnUiThread { if (!isFinishing && !isDestroyed) done(result) }
        }
    }

    fun Activity.dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    fun Activity.header(title: String) = TextView(this).apply {
        text = title
        textSize = 18f
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(16), 0, dp(4))
    }

    fun Activity.button(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener { onClick() }
    }
}
