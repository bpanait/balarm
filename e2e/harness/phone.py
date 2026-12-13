"""Puts the receiver into the device states from the design doc's test matrix, and back."""

from __future__ import annotations

import time

from . import PACKAGE
from .adb import Adb, DeviceStateError, find_node

MAIN_ACTIVITY = f"{PACKAGE}/.ui.MainActivity"

STATES = {
    "foreground": {"foreground"},
    "background": {"background"},
    "process_killed": {"killed"},
    "locked_silent": {"silent", "locked"},
    "zero_alarm_volume": {"background", "zero_volume"},
    "doze": {"background", "doze"},
    "locked_silent_doze_killed_zero": {"killed", "silent", "zero_volume", "doze", "locked"},
}


class Phone:
    def __init__(self, adb: Adb):
        self.adb = adb
        self.baseline_alarm_volume: int | None = None

    def capture_baseline(self) -> None:
        self.baseline_alarm_volume = self.adb.stream_volume()

    def launch(self) -> None:
        self.adb.start_activity(MAIN_ACTIVITY)

    def wait_for_text(self, fragment: str, timeout: float = 15) -> None:
        deadline = time.time() + timeout
        while True:
            if any(fragment in n.text for n in self.adb.ui_nodes()):
                return
            if time.time() >= deadline:
                raise DeviceStateError(f"text containing {fragment!r} not shown; {self.adb.describe_screen()}")
            if not self.adb.dismiss_foreign_dialogs():
                time.sleep(0.5)

    def enroll(self, link: str) -> None:
        self.adb.wake_and_unlock()
        self.adb.open_uri(link, MAIN_ACTIVITY)
        self.adb.tap_label("Enroll")
        self.wait_for_text("✓ Enrolled")

    def start_local_test_alarm(self) -> None:
        self.adb.wake_and_unlock()
        self.launch()
        self.adb.tap_label("Test alarm locally")

    def configure(self, state: str) -> dict:
        """Apply a named state; returns what was verified, for the test record."""
        parts = STATES[state]
        facts: dict = {"state": state}
        if "foreground" in parts:
            self.launch()
        if "background" in parts:
            self.launch()
            self.adb.home()
        if "killed" in parts:
            self.launch()
            self.adb.kill_background(PACKAGE)
            facts["pid_after_kill"] = self.adb.pidof(PACKAGE)
        if "silent" in parts:
            self.adb.set_ringer_mode("SILENT")
            facts["ringer_mode"] = self.adb.ringer_mode()
        if "zero_volume" in parts:
            facts["alarm_volume_set"] = self.adb.set_stream_volume(0)
        if "doze" in parts:
            self.adb.force_doze()  # includes screen off
            facts["deep_idle"] = self.adb.deep_idle_state()
        if "locked" in parts:
            self.adb.screen_off()
            facts["wakefulness"] = self.adb.wakefulness()
            facts["keyguard"] = self.adb.keyguard_showing()
        facts["alarm_volume_before"] = self.adb.stream_volume()
        return facts

    def dismiss_via_notification(self, timeout: float = 8) -> float:
        """Tap Dismiss on the alarm notification (on the lock screen if locked). Returns tap time.
        Each UI dump takes seconds on a slow emulator, so open the shade first and poll."""
        start = time.time()
        if self.adb.wakefulness() != "Awake":
            self.adb.wake()
        self.adb.expand_notifications()
        while True:
            nodes = self.adb.ui_nodes()
            node = find_node(nodes, "Dismiss")
            if node:
                t = time.time()
                self.adb.tap(*node.center)
                return t
            if time.time() - start >= timeout:
                raise DeviceStateError(
                    f"alarm notification with a Dismiss action not found after {time.time() - start:.1f}s; "
                    f"{self.adb.describe_screen(nodes)}"
                )
            self.adb.expand_notifications()

    def restore(self) -> None:
        """Back to a known baseline. Every step tolerates the state already being restored."""
        self.adb.unforce_doze()
        try:
            self.adb.set_ringer_mode("NORMAL")
        except DeviceStateError:
            pass
        self.adb.set_dnd("off")
        try:
            self.adb.wake_and_unlock()
        except DeviceStateError:
            pass
        self.adb.collapse_panels()
        # Stop anything a failed test left ringing, so the next test starts silent.
        try:
            self.launch()
            self.adb.tap_label("Stop alarm", timeout=5)
        except DeviceStateError:
            pass
        if self.baseline_alarm_volume is not None:
            try:
                self.adb.set_stream_volume(self.baseline_alarm_volume)
            except DeviceStateError:
                pass
        self.adb.set_standby_bucket(PACKAGE, "active")
        self.adb.home()
