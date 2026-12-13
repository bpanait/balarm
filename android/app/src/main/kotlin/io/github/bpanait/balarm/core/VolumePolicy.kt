package io.github.bpanait.balarm.core

import kotlin.math.ceil

/** Alarm-stream volume change made for one session: what it was, and what Balarm set. */
data class VolumePlan(val original: Int, val target: Int)

object VolumePolicy {
    /** Raise the alarm stream to the configured floor; never lower it. Null means leave it alone. */
    fun plan(current: Int, min: Int, max: Int, floorPercent: Int): VolumePlan? {
        if (max <= 0) return null
        val floor = ceil(max * floorPercent.coerceIn(0, 100) / 100.0).toInt().coerceIn(min, max)
        return if (current < floor) VolumePlan(current, floor) else null
    }

    /** Restore only if the volume is still what Balarm set, so a user's own change is kept. */
    fun shouldRestore(plan: VolumePlan, currentNow: Int): Boolean = currentNow == plan.target
}
