"""The real path: backend -> Google FCM -> phone -> virtual speaker, in the M0 device states.

As in test_00: Android's playback record, the captured sound and its timing are all checked."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from harness import RECEIVER, SENDER
from harness.phone import STATES
from harness.signal import HEARD_SPAN_SECONDS

ONSET_DEADLINE = float(os.environ.get("BALARM_E2E_ONSET_DEADLINE", "10"))
TARGET_ONSET = 5.0  # design target (p99); a slower success is recorded, not hidden


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


@pytest.mark.fcm
@pytest.mark.parametrize("state", list(STATES))
def test_remote_alarm(state, clean_phone, backend, capture, capture_verified, fcm_ready, record):
    record["facts"] = clean_phone.configure(state)
    volume_before = record["facts"]["alarm_volume_before"]
    capture.require_healthy()
    record["idle"] = capture.assert_no_alarm(1.0)

    t0 = time.time()
    alarm = backend.trigger_alarm(SENDER, RECEIVER)
    record.update(alarm_id=alarm["id"], submit_status=alarm["status"], submit_seconds=time.time() - t0)
    assert alarm["status"] == "submitted", f"FCM did not accept the message: {alarm['submit_error']}"

    onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
    record.update(
        onset_latency=onset.epoch - t0,
        heard_latency=onset.confirmed - t0,
        within_target=onset.epoch - t0 <= TARGET_ONSET,
    )
    record["android"] = clean_phone.assert_ringing()
    _, seen = backend.wait_for_event(alarm["id"], "playback_started", SENDER, timeout=10)
    record["playback_event_latency"] = seen - t0
    record["presence"] = capture.assert_present(onset.epoch, onset.epoch + HEARD_SPAN_SECONDS)

    tap = clean_phone.dismiss_via_notification()
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=3)
    record["stop_latency"] = max(0.0, stopped - tap)
    assert stopped - tap < 1.0, f"audio continued {stopped - tap:.2f}s after Dismiss"
    record["android_after"] = clean_phone.wait_until_quiet(timeout=3)
    backend.wait_for_event(alarm["id"], "dismissed", SENDER, timeout=10)
    received, _ = backend.wait_for_event(alarm["id"], "received", SENDER, timeout=1)
    record["delivered_priority"] = received.get("detail")
    assert clean_phone.adb.stream_volume() == volume_before, "alarm volume was not restored"


@pytest.mark.fcm
def test_remote_alarm_times_out(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    clean_phone.configure("background")
    t0 = time.time()
    alarm = backend.trigger_alarm(SENDER, RECEIVER, duration=8)
    onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
    record["android"] = clean_phone.assert_ringing()
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=8 + 3)
    record.update(alarm_id=alarm["id"], rang_for=stopped - onset.epoch)
    record["android_after"] = clean_phone.wait_until_quiet(timeout=3)
    record["presence"] = capture.assert_present(onset.epoch, stopped)
    assert 8 - 1.5 <= stopped - onset.epoch <= 8 + 1.5
    view = backend.wait_for_event(alarm["id"], "timed_out", SENDER, timeout=10)[0]
    assert backend.alarm(alarm["id"], SENDER)["status"] == "timed_out", view


def _crafted(issued: datetime, lifetime_s: int, duration_s: int) -> dict[str, str]:
    return {
        "type": "ring",
        "schema_version": "1",
        "alarm_id": str(uuid.uuid4()),
        "sender_id": SENDER,
        "recipient_id": RECEIVER,
        "issued_at": iso(issued),
        "expires_at": iso(issued + timedelta(seconds=lifetime_s)),
        "duration_seconds": str(duration_s),
    }


@pytest.mark.fcm
def test_expired_request_never_rings(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    clean_phone.configure("background")
    data = _crafted(datetime.now(timezone.utc) - timedelta(seconds=60), 30, 8)
    result = backend.raw_push(RECEIVER, data)
    assert result.ok, result.error_code
    record["idle"] = capture.assert_no_alarm(12.0)
    record["android"] = clean_phone.assert_quiet()
    log = clean_phone.adb.logcat("Balarm:*")
    assert f"BALARM_REJECTED reason=expired alarm={data['alarm_id']}" in log, "phone did not report the expiry"


@pytest.mark.fcm
def test_duplicate_delivery_rings_once_without_extension(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    clean_phone.configure("background")
    data = _crafted(datetime.now(timezone.utc), 30, 8)
    t0 = time.time()
    assert backend.raw_push(RECEIVER, data).ok
    onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
    record["android"] = clean_phone.assert_ringing()
    time.sleep(3)
    assert backend.raw_push(RECEIVER, data).ok  # same alarm ID again, mid-ring
    stopped = capture.wait_for_stop(after=onset.epoch, timeout=8 + 4)
    record["rang_for"] = stopped - onset.epoch
    record["android_after"] = clean_phone.wait_until_quiet(timeout=3)
    assert stopped - onset.epoch <= 8 + 1.5, "duplicate delivery extended the alarm"
    log = clean_phone.adb.logcat("Balarm:*")
    assert log.count(f"BALARM_SESSION start alarm={data['alarm_id']}") == 1
