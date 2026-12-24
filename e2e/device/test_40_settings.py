"""M1 receiver settings, changed through the real Settings screen: receiving off, loudness and
the time limit. The phone is the receiver again, with its original identity."""

from __future__ import annotations

import math
import os
import time

import pytest

from harness import RECEIVER, SENDER

ONSET_DEADLINE = float(os.environ.get("BALARM_E2E_ONSET_DEADLINE", "10"))

state: dict[str, bool] = {}


def need() -> None:
    if not state.get("receiver"):
        pytest.skip("needs the phone set up as the receiver again (first test in this file)")


@pytest.mark.fcm
def test_phone_is_the_receiver_again(clean_phone, backend, fcm_ready):
    clean_phone.enroll(backend.link_for(RECEIVER, [SENDER]), RECEIVER)
    clean_phone.launch_fresh()
    clean_phone.wait_for_text(f"Ring {SENDER}")
    state["receiver"] = True


@pytest.mark.fcm
def test_receiving_off_refuses_every_ring_until_turned_back_on(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need()
    clean_phone.open_settings()
    clean_phone.adb.tap_label("Receive alarms")  # a switch, on by default
    clean_phone.launch_fresh()
    clean_phone.wait_for_text("Receiving is off")

    clean_phone.configure("background")
    alarm = backend.trigger_alarm(SENDER, RECEIVER, duration=6)
    assert alarm["status"] == "submitted", f"FCM did not accept the message: {alarm['submit_error']}"
    rejected, _ = backend.wait_for_event(alarm["id"], "rejected", SENDER, timeout=30)
    assert rejected["error_code"] == "reception_disabled", rejected
    record["idle"] = capture.assert_no_alarm(5.0)
    record["android"] = clean_phone.assert_quiet()

    clean_phone.tap_on_main_screen("Turn receiving on")
    clean_phone.wait_for_gone("Receiving is off")
    clean_phone.configure("background")
    t0 = time.time()
    alarm = backend.trigger_alarm(SENDER, RECEIVER, duration=6)
    onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
    record["android_on"] = clean_phone.assert_ringing()
    capture.wait_for_stop(after=onset.epoch, timeout=10)
    backend.wait_for_event(alarm["id"], "timed_out", SENDER, timeout=15)


@pytest.mark.fcm
def test_loudness_and_time_limit_apply_to_the_next_ring(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need()
    clean_phone.open_settings()
    clean_phone.tap_scrolling("Medium (50%)")
    clean_phone.tap_scrolling("30 seconds")
    try:
        volume_before = clean_phone.adb.set_stream_volume(0)
        lo, hi = clean_phone.adb.stream_min_max()
        expected = max(lo, math.ceil(hi * 50 / 100))
        clean_phone.configure("background")

        t0 = time.time()
        alarm = backend.trigger_alarm(SENDER, RECEIVER)  # asks for the server's maximum (2 minutes)
        assert alarm["duration_seconds"] == 120, alarm
        onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
        facts = clean_phone.assert_ringing()
        record.update(android=facts, expected_volume=expected, volume_before=volume_before)
        assert facts["alarm_volume"] == expected, f"alarm volume {facts['alarm_volume']}, expected Medium = {expected} of {hi}"

        started, _ = backend.wait_for_event(alarm["id"], "playback_started", SENDER, timeout=10)
        assert started["detail"] == "duration_seconds=30", started  # tells the sender the real limit

        stopped = capture.wait_for_stop(after=onset.epoch, timeout=45)
        record["rang_seconds"] = stopped - onset.epoch
        assert 27 <= stopped - onset.epoch <= 36, f"rang {stopped - onset.epoch:.1f}s with a 30-second limit"
        backend.wait_for_event(alarm["id"], "timed_out", SENDER, timeout=15)
        clean_phone.wait_until_quiet(timeout=3)
        assert clean_phone.adb.stream_volume() == volume_before, "alarm volume was not put back"
    finally:
        clean_phone.restore()
        clean_phone.open_settings()
        clean_phone.tap_scrolling("Loud (80%)")
        clean_phone.tap_scrolling("1 minute")
