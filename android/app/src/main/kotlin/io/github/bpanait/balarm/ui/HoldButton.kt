package io.github.bpanait.balarm.ui

import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ClipDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.animation.LinearInterpolator
import android.widget.Button

/**
 * A button that fires only after being held for [holdMs], so a pocket or a stray tap can't ring
 * anyone. A fill sweeps across while it is held; letting go early cancels. Accessibility services
 * and keyboards, which "click" rather than hold, go through [onConfirmRequest] instead.
 */
@SuppressLint("ViewConstructor")
class HoldButton(
    context: Context,
    label: String,
    private val holdMs: Long = 1_000L,
    private val onFire: () -> Unit,
    private val onTooShort: () -> Unit,
    private val onConfirmRequest: () -> Unit,
) : Button(context) {
    private val fill = ClipDrawable(rounded(FILL), Gravity.START, ClipDrawable.HORIZONTAL)
    private var animator: ValueAnimator? = null
    private var fired = false
    private var holding = false
    private val fire = Runnable {
        fired = true
        fill.level = MAX_LEVEL
        performHapticFeedback(HapticFeedbackConstants.CONFIRM)
        onFire()
    }

    init {
        text = label
        isAllCaps = false
        textSize = 22f
        setTypeface(typeface, Typeface.BOLD)
        setTextColor(Color.WHITE)
        background = LayerDrawable(arrayOf(rounded(BASE), fill))
        val pad = (20 * resources.displayMetrics.density).toInt()
        setPadding(pad, pad, pad, pad)
        minHeight = (88 * resources.displayMetrics.density).toInt()
        // Read out by TalkBack, which activates with a click (handled by performClick).
        contentDescription = "$label. Double-tap, then confirm."
    }

    @SuppressLint("ClickableViewAccessibility") // clicks from accessibility go through performClick
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> start()
            MotionEvent.ACTION_MOVE -> if (!inside(event)) stop(cancelled = true)
            MotionEvent.ACTION_UP -> stop(cancelled = false)
            MotionEvent.ACTION_CANCEL -> stop(cancelled = true)
        }
        return true
    }

    override fun onDetachedFromWindow() {
        stop(cancelled = true)
        super.onDetachedFromWindow()
    }

    override fun performClick(): Boolean {
        super.performClick()
        onConfirmRequest()
        return true
    }

    private fun start() {
        fired = false
        holding = true
        isPressed = true
        animator?.cancel()
        animator = ValueAnimator.ofInt(0, MAX_LEVEL).apply {
            duration = holdMs
            interpolator = LinearInterpolator()
            addUpdateListener { fill.level = it.animatedValue as Int }
            start()
        }
        postDelayed(fire, holdMs)
    }

    private fun stop(cancelled: Boolean) {
        if (!holding) return
        holding = false
        isPressed = false
        removeCallbacks(fire)
        animator?.cancel()
        if (!fired) {
            fill.level = 0
            if (!cancelled) onTooShort()
        } else {
            postDelayed({ fill.level = 0 }, 400)
        }
    }

    private fun inside(e: MotionEvent): Boolean = e.x >= 0 && e.y >= 0 && e.x <= width && e.y <= height

    private fun rounded(color: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = 16 * resources.displayMetrics.density
    }

    private companion object {
        const val MAX_LEVEL = 10_000
        val BASE = Color.rgb(0xC6, 0x28, 0x28)
        val FILL = Color.rgb(0x7F, 0x00, 0x00)
    }
}
