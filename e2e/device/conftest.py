"""Fixtures for tests that need a running emulator.

Environment:
  BALARM_E2E_SERIAL        adb serial (default emulator-5554)
  BALARM_E2E_GRPC          emulator gRPC endpoint (default 127.0.0.1:8554)
  BALARM_E2E_APK           APK to install (default: the e2e build output)
  BALARM_E2E_ARTIFACTS     where WAVs, logcat and metrics go (default e2e/artifacts)
  BALARM_FCM_CREDENTIALS   service-account JSON for the test Firebase project (FCM tests skip without it)
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest

from harness import LOCAL_TEST_SECONDS, PACKAGE, RECEIVER, REPO_ROOT, SENDER
from harness.adb import Adb, app_failures
from harness.audio import AudioCapture, CaptureError
from harness.backend import TestBackend
from harness.phone import Phone

ARTIFACTS = Path(os.environ.get("BALARM_E2E_ARTIFACTS", REPO_ROOT / "e2e/artifacts"))
APK = Path(os.environ.get("BALARM_E2E_APK", REPO_ROOT / "android/app/build/outputs/apk/e2e/app-e2e.apk"))


def pytest_collection_modifyitems(items):
    for item in items:
        item.add_marker(pytest.mark.device)


def keep_app_log(adb: Adb, artifacts: Path) -> None:
    """Append the app's, Firebase's and WorkManager's lines since the last logcat clear to
    app.log, so registration and other background work stays visible for the whole session."""
    with open(artifacts / "app.log", "a") as f:
        f.write(adb.app_log())


@pytest.fixture(scope="session")
def artifacts() -> Path:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    return ARTIFACTS


@pytest.fixture(scope="session")
def adb(artifacts) -> Adb:
    device = Adb(os.environ.get("BALARM_E2E_SERIAL", "emulator-5554"), log_path=artifacts / "adb.log")
    device.wait_for_boot()
    device.prepare_for_tests()
    return device


@pytest.fixture(scope="session")
def installed(adb) -> None:
    assert APK.is_file(), f"APK not found: {APK}"
    adb.install(APK)  # -g grants runtime permissions such as POST_NOTIFICATIONS
    adb.appops_allow(PACKAGE, "SCHEDULE_EXACT_ALARM")


@pytest.fixture(scope="session")
def capture(artifacts):
    cap = AudioCapture(os.environ.get("BALARM_E2E_GRPC", "127.0.0.1:8554")).start()
    yield cap
    cap.save(artifacts / "session-audio.wav")
    cap.stop()


@pytest.fixture(scope="session")
def backend(artifacts):
    b = TestBackend(artifacts).start()
    b.create_device(SENDER)
    b.create_device(RECEIVER)
    b.pair(SENDER, RECEIVER)
    yield b
    b.stop()


@pytest.fixture(scope="session")
def phone(adb, installed, backend, artifacts) -> Phone:
    p = Phone(adb)
    backend.connect_device(adb)
    try:
        p.enroll(backend.link_for(RECEIVER, [SENDER]), RECEIVER)
    except Exception:
        (artifacts / "enroll-failure.logcat.txt").write_text(adb.logcat())
        adb.screenshot(artifacts / "enroll-failure.png")
        raise
    adb.home()
    p.capture_baseline()
    return p


@pytest.fixture(scope="session")
def capture_verified(phone, capture, artifacts) -> None:
    """Prove the capture path hears the alarm start and stop before trusting any negative result.
    Uses no UI beyond the start button, so UI timing cannot fail it. A failure here is an
    infrastructure ERROR, not a test failure and never a pass."""
    try:
        capture.require_healthy()
        t0 = time.time()
        phone.start_local_test_alarm()
        onset = capture.wait_for_alarm(after=t0, timeout=15)
        capture.wait_for_stop(after=onset.epoch, timeout=LOCAL_TEST_SECONDS + 5)
    except (AssertionError, CaptureError) as exc:
        capture.save(artifacts / "capture-baseline-failure.wav")
        (artifacts / "capture-baseline-failure.logcat.txt").write_text(phone.adb.logcat())
        try:  # did the app play while capture heard nothing? That points at the capture path.
            android = phone.playback()
        except Exception as probe:  # noqa: BLE001 - diagnostic only
            android = f"unavailable: {probe}"
        raise CaptureError(f"audio capture baseline failed: {exc}; Android playback record: {android}") from exc
    finally:
        phone.restore()


@pytest.fixture(scope="session")
def fcm_ready(phone, backend, artifacts) -> dict:
    if not backend.fcm:
        pytest.skip("FCM credentials not configured (BALARM_FCM_CREDENTIALS)")
    try:
        return backend.wait_for_registration(RECEIVER, timeout=300)
    except TimeoutError:
        (artifacts / "registration-failure.logcat.txt").write_text(phone.adb.logcat())
        keep_app_log(phone.adb, artifacts)
        raise


@pytest.fixture
def record(request, artifacts, adb, capture):
    """Per-test metrics line, logcat and audio excerpt. Failures keep their evidence."""
    data: dict = {"test": request.node.name, "started": time.time()}
    keep_app_log(adb, artifacts)  # the clear below would lose it
    adb.logcat_clear()
    yield data
    data["finished"] = time.time()
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.name)
    logcat = adb.logcat()
    (artifacts / f"{safe}.logcat.txt").write_text(logcat)
    data["app_failures"] = app_failures(logcat, PACKAGE)
    data["timeline"] = dict(capture.timeline.stats)
    data["pattern_score"] = capture.pattern_score(data["started"], data["finished"])
    capture.save(artifacts / f"{safe}.wav", data["started"], data["finished"])
    with open(artifacts / "metrics.jsonl", "a") as f:
        f.write(json.dumps(data, default=str) + "\n")
    if data["app_failures"]:
        pytest.fail(f"{PACKAGE} crashed or stopped responding: {data['app_failures']}")


@pytest.fixture
def clean_phone(phone):
    phone.restore()
    yield phone
    phone.restore()
