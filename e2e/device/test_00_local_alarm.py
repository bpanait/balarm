"""Local alarm path: no FCM involved. Proves playback, capture, dismissal and timeout.

Each test checks three things: Android's own playback record (Balarm playing an alarm that
Android has not muted, at an audible volume), the captured sound (the alarm's four sounds,
recognized despite emulator stutter), and timing taken from when the sound starts and stops.
"""

from __future__ import annotations

import time

from harness import LOCAL_TEST_SECONDS
from harness.signal import HEARD_SPAN_SECONDS


def test_silence_while_idle(clean_phone, capture, capture_verified, record):
    """Negative control: nothing from Balarm playing, and nothing like the alarm heard."""
    record["android"] = clean_phone.assert_quiet()
    record["idle"] = capture.assert_no_alarm(3.0)


def test_local_alarm_audible_then_dismissed(clean_phone, capture, capture_verified, record):
    volume_before = clean_phone.adb.stream_volume()
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    # The test alarm lasts 10 s and UI dumps are slow on CI: open the shade while capture
    # listens for the alarm, so Dismiss can be found well before the alarm ends by itself.
    clean_phone.adb.expand_notifications()
    onset = capture.wait_for_alarm(after=t0, timeout=6)
    record.update(onset_latency=onset.epoch - t0, heard_latency=onset.confirmed - t0)
    record["android"] = clean_phone.assert_ringing()

    tap = clean_phone.dismiss_via_notification()
    assert tap - onset.epoch < LOCAL_TEST_SECONDS - 1, "Dismiss was tapped too late to prove it stops the alarm"
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=3)
    record["stop_latency"] = max(0.0, stopped - tap)
    assert stopped - tap < 1.0, f"audio continued {stopped - tap:.2f}s after Dismiss"
    record["android_after"] = clean_phone.wait_until_quiet(timeout=3)
    # Continuous playback until Dismiss, judged afterwards from the recording.
    if tap - onset.epoch >= HEARD_SPAN_SECONDS:
        record["presence"] = capture.assert_present(onset.epoch, tap)
    assert clean_phone.adb.stream_volume() == volume_before


def test_local_alarm_stops_by_itself(clean_phone, capture, capture_verified, record):
    t0 = time.time()
    clean_phone.start_local_test_alarm()
    onset = capture.wait_for_alarm(after=t0, timeout=6)
    record.update(onset_latency=onset.epoch - t0, heard_latency=onset.confirmed - t0)
    record["android"] = clean_phone.assert_ringing()
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=LOCAL_TEST_SECONDS + 3)
    record["rang_for"] = stopped - onset.epoch
    record["android_after"] = clean_phone.wait_until_quiet(timeout=3)
    record["presence"] = capture.assert_present(onset.epoch, stopped)
    # The last sound can end up to one pattern pause (0.4 s) before the deadline.
    assert LOCAL_TEST_SECONDS - 1.5 <= stopped - onset.epoch <= LOCAL_TEST_SECONDS + 1.5
