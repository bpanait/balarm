"""Balarm end-to-end harness: emulator audio capture, signal matching, device control, backend."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ALARM_WAV = REPO_ROOT / "android/app/src/main/res/raw/balarm_alarm.wav"
PACKAGE = "io.github.bpanait.balarm"

# Device IDs used by the E2E backend.
SENDER = "ci-sender"
RECEIVER = "ci-receiver"
