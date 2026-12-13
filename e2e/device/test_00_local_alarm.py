"""Local alarm path: no FCM involved. Proves playback, capture, dismissal and timeout."""

from __future__ import annotations

import time

from harness import LOCAL_TEST_SECONDS
from harness.signal import PERIOD_SECONDS


def test_silence_while_idle(clean_phone, capture, capture_verified, record):
    """Negative control: nothing matching the alarm while the phone is idle."""
    record["score"] = capture.assert_no_alarm(3.0)


def test_local_alarm_audible_then_dismissed(clean_phone, capture, capture_verified, record):
    volume_before = clean_phone.adb.stream_volume()
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    # The test alarm lasts 10 s and UI dumps are slow on CI: open the shade while capture
    # looks for the onset, so Dismiss can be found well before the alarm ends by itself.
    clean_phone.adb.expand_notifications()
    onset = capture.wait_for_alarm(after=t0, timeout=5)
    record.update(onset_latency=onset.epoch - t0, onset_score=onset.score)

    tap = clean_phone.dismiss_via_notification()
    assert tap - onset.epoch < LOCAL_TEST_SECONDS - 1, "Dismiss was tapped too late to prove it stops the alarm"
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=3)
    record["stop_latency"] = max(0.0, stopped - tap)
    assert stopped - tap < 1.0, f"audio continued {stopped - tap:.2f}s after Dismiss"
    # Continuous playback until Dismiss, judged afterwards from the recorded timeline.
    if tap - onset.epoch >= 2 * PERIOD_SECONDS:
        record["presence_scores"] = capture.assert_present(onset.epoch, 2 * PERIOD_SECONDS)
    assert clean_phone.adb.stream_volume() == volume_before


def test_local_alarm_stops_by_itself(clean_phone, capture, capture_verified, record):
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    onset = capture.wait_for_alarm(after=t0, timeout=5)
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=LOCAL_TEST_SECONDS + 3)
    record["rang_for"] = stopped - onset.epoch
    # The last sound can end up to one pattern pause (0.4 s) before the deadline.
    assert LOCAL_TEST_SECONDS - 1.5 <= stopped - onset.epoch <= LOCAL_TEST_SECONDS + 1.5
