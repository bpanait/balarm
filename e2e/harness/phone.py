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
        self._uid: int | None = None

    @property
    def uid(self) -> int:
        if self._uid is None:
            self._uid = self.adb.package_uid(PACKAGE)
        return self._uid

    # ---------------------------------------------------------------- Android's playback record

    def playback(self) -> dict:
        """What Android itself records about Balarm's audio: each player's state, usage and mute
        reasons, plus the alarm stream volume. Kept in the test record as evidence."""
        everyone = self.adb.audio_players()
        ours = [p for p in everyone if p.uid == self.uid]
        return {
            "players": [f"{p.state} {p.usage}" + (f" muted:{'+'.join(p.muted)}" if p.muted else "") for p in ours],
            "ringing": any(p.state == "started" and p.usage == "USAGE_ALARM" and not p.muted for p in ours),
            "playing": any(p.state == "started" for p in ours),
            "alarm_volume": self.adb.stream_volume(),
            "other_players": len(everyone) - len(ours),
        }

    def assert_ringing(self) -> dict:
        """Android reports Balarm playing an alarm-usage sound that it has not muted, with the
        alarm stream audible. This is the primary pass/fail check: it does not depend on how
        well the emulator's audio came through."""
        facts = self.playback()
        if not facts["ringing"] or facts["alarm_volume"] <= 0:
            lines = [p.line for p in self.adb.audio_players()][:8]
            if not lines:  # nothing parsed at all: show the raw record in case its format changed
                lines = [self.adb.shell("dumpsys audio | grep -A 6 '  players:'", check=False)[:1500]]
            raise AssertionError(f"Android does not report the alarm as audible: {facts}; players: {lines}")
        return facts

    def assert_quiet(self) -> dict:
        facts = self.playback()
        assert not facts["playing"], f"Android reports Balarm playing: {facts}"
        return facts

    def wait_until_quiet(self, timeout: float = 3) -> dict:
        """Android reports no Balarm player running (stopped or released)."""
        deadline = time.time() + timeout
        while True:
            facts = self.playback()
            if not facts["playing"]:
                return facts
            if time.time() >= deadline:
                raise AssertionError(f"Android still reports Balarm playing {timeout:.0f}s later: {facts}")
            time.sleep(0.3)

    # ---------------------------------------------------------------- UI and states

    def capture_baseline(self) -> None:
        self.baseline_alarm_volume = self.adb.stream_volume()

    def launch(self) -> None:
        self.adb.start_activity(MAIN_ACTIVITY)

    def launch_fresh(self) -> None:
        """The main screen with nothing on top of it (closes screens a test left open)."""
        self.adb.wake_and_unlock()
        self.adb.start_activity(MAIN_ACTIVITY, "--activity-clear-task")

    def wait_for_text(self, fragment: str, timeout: float = 15) -> None:
        deadline = time.time() + timeout
        while True:
            if any(fragment in n.text for n in self.adb.ui_nodes()):
                return
            if time.time() >= deadline:
                raise DeviceStateError(f"text containing {fragment!r} not shown; {self.adb.describe_screen()}")
            if not self.adb.dismiss_foreign_dialogs():
                time.sleep(0.5)

    def enroll(self, link: str, device_id: str) -> None:
        self.adb.wake_and_unlock()
        self.adb.open_uri(link, MAIN_ACTIVITY)
        self.adb.tap_label("Enroll")
        # Near the top of the main screen; the readiness list can be below the fold.
        self.wait_for_text(f"This phone: {device_id}")

    def tap_scrolling(self, label: str) -> None:
        """Tap `label` on the current (scrollable, dialog-free) screen, scrolling down to it."""
        self.adb.tap(*self.adb.find_scrolling(label).center)

    def open_settings(self) -> None:
        self.tap_on_main_screen("Settings")
        self.wait_for_text("Receive alarms")

    def tap_on_main_screen(self, label: str) -> None:
        """Open the main screen from the top and tap `label`, scrolling to it if needed."""
        self.launch_fresh()
        self.wait_for_text("People")
        self.adb.tap(*self.adb.find_scrolling(label).center)

    def screen_texts(self) -> list[str]:
        return [n.text or n.desc for n in self.adb.ui_nodes() if n.text or n.desc]

    def wait_for_gone(self, fragment: str, timeout: float = 15) -> None:
        deadline = time.time() + timeout
        while any(fragment in t for t in self.screen_texts()):
            if time.time() >= deadline:
                raise DeviceStateError(f"text containing {fragment!r} still shown; {self.adb.describe_screen()}")
            time.sleep(0.5)

    def open_link(self, uri: str) -> None:
        self.adb.wake_and_unlock()
        self.adb.open_uri(uri, MAIN_ACTIVITY)

    def confirm(self, title_fragment: str, timeout: float = 20) -> None:
        """Wait for a dialog whose text contains title_fragment and press its positive button."""
        self.wait_for_text(title_fragment, timeout=timeout)
        self.adb.tap_resource("android:id/button1")

    def read_invite_link(self, timeout: float = 30) -> str:
        """The link the invite screen shows under its QR code."""
        deadline = time.time() + timeout
        while True:
            for text in self.screen_texts():
                if text.startswith("balarm://pair?") or "/pair#" in text:
                    return text
            if time.time() >= deadline:
                raise DeviceStateError(f"invite screen shows no link; {self.adb.describe_screen()}")
            time.sleep(0.5)

    def start_local_test_alarm(self) -> None:
        self.tap_on_main_screen("Test alarm locally")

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
        # Stop anything a failed test left ringing, so the next test starts silent. Asking
        # Android first avoids a slow screen dump when nothing is playing.
        try:
            if self.playback()["playing"]:
                self.tap_on_main_screen("Stop alarm")
        except DeviceStateError:
            pass
        if self.baseline_alarm_volume is not None:
            try:
                self.adb.set_stream_volume(self.baseline_alarm_volume)
            except DeviceStateError:
                pass
        self.adb.set_standby_bucket(PACKAGE, "active")
        self.adb.home()
