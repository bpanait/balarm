"""Local alarm path: no FCM involved. Proves playback, capture, dismissal and timeout."""

from __future__ import annotations

import time

from harness.signal import PERIOD_SECONDS

LOCAL_TEST_SECONDS = 10  # AlarmForegroundService.LOCAL_TEST_DURATION_MS


def test_silence_while_idle(clean_phone, capture, capture_verified, record):
    """Negative control: nothing matching the alarm while the phone is idle."""
    record["score"] = capture.assert_no_alarm(3.0)


def test_local_alarm_audible_then_dismissed(clean_phone, capture, capture_verified, record):
    volume_before = clean_phone.adb.stream_volume()
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    onset = capture.wait_for_alarm(after=t0, timeout=5)
    record.update(onset_latency=onset.epoch - t0, onset_score=onset.score)
    record["presence_scores"] = capture.assert_present(onset.epoch, 2 * PERIOD_SECONDS)

    tap = clean_phone.dismiss_via_notification()
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=3)
    record["stop_latency"] = max(0.0, stopped - tap)
    assert stopped - tap < 1.0, f"audio continued {stopped - tap:.2f}s after Dismiss"
    assert clean_phone.adb.stream_volume() == volume_before


def test_local_alarm_stops_by_itself(clean_phone, capture, capture_verified, record):
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    onset = capture.wait_for_alarm(after=t0, timeout=5)
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=LOCAL_TEST_SECONDS + 3)
    record["rang_for"] = stopped - onset.epoch
    # The last sound can end up to one pattern pause (0.4 s) before the deadline.
    assert LOCAL_TEST_SECONDS - 1.5 <= stopped - onset.epoch <= LOCAL_TEST_SECONDS + 1.5
