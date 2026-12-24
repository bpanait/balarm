"""ADB device control for E2E tests. Every state change is verified through OS diagnostics,
because an ADB command exiting 0 does not prove the device reached the requested state.

Shell commands were checked against the Android 17 (API 37) system image: `cmd audio
set-ringer-mode|set-volume|get-stream-volume`, `cmd notification set_dnd`,
`dumpsys deviceidle force-idle deep`, `wm dismiss-keyguard`.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import PACKAGE

STREAM_ALARM = 4
# logcat filter for Adb.app_log: everything else silenced.
APP_LOG_TAGS = ("Balarm:V", "FirebaseMessaging:V", "FirebaseInstallations:V", "FirebaseApp:V", "WM-WorkerWrapper:V", "*:S")
RINGER_MODES = {"SILENT": 0, "VIBRATE": 1, "NORMAL": 2}


class DeviceStateError(RuntimeError):
    """The device did not reach a requested state: the test setup is invalid."""


# ---------------------------------------------------------------- pure parsers (unit-tested)


def parse_last_int(text: str) -> int | None:
    found = re.findall(r"-?\d+", text)
    return int(found[-1]) if found else None


def parse_wakefulness(dumpsys_power: str) -> str | None:
    m = re.search(r"mWakefulness=(\w+)", dumpsys_power)
    return m.group(1) if m else None


def parse_keyguard_showing(dumpsys: str) -> bool | None:
    """Keyguard state from `dumpsys activity activities` (KeyguardController, authoritative) or,
    failing that, `dumpsys window`. The window manager's isKeyguardShowing is SystemUI's cached
    report and stays true while SystemUI is not responding, so it is only a fallback."""
    m = re.search(r"KeyguardController:\s*\n\s*mKeyguardShowing=(true|false)", dumpsys)
    if m:
        return m.group(1) == "true"
    for pattern in (r"isKeyguardShowing=(true|false)", r"mDreamingLockscreen=(true|false)"):
        m = re.search(pattern, dumpsys)
        if m:
            return m.group(1) == "true"
    return None


@dataclass(frozen=True)
class UiNode:
    text: str
    desc: str
    resource_id: str
    clickable: bool
    bounds: tuple[int, int, int, int]

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2


def parse_ui_nodes(xml_text: str) -> list[UiNode]:
    start = xml_text.find("<?xml")
    if start < 0:
        start = xml_text.find("<hierarchy")
    root = ET.fromstring(xml_text[start:].strip())
    nodes = []
    for el in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", el.get("bounds", ""))
        if not m:
            continue
        nodes.append(
            UiNode(
                el.get("text", ""),
                el.get("content-desc", ""),
                el.get("resource-id", ""),
                el.get("clickable") == "true",
                tuple(int(v) for v in m.groups()),
            )
        )
    return nodes


def parse_blocking_dialog(focus: str) -> tuple[str, str] | None:
    """('Not Responding'|'Error', package) when the focused window is a system ANR/crash dialog."""
    m = re.search(r"Application (Not Responding|Error): ([\w.]+)", focus)
    return (m.group(1), m.group(2)) if m else None


def app_failures(logcat_text: str, package: str) -> list[str]:
    """Crashes and ANRs of `package` in a threadtime logcat dump."""
    found = []
    lines = logcat_text.splitlines()
    for i, line in enumerate(lines):
        if f"ANR in {package}" in line:
            found.append(line.strip())
        elif "FATAL EXCEPTION" in line:
            # threadtime: date time pid tid level tag: message. "Process:" follows from the same pid.
            pid = line.split()[2] if len(line.split()) > 2 else None
            for nxt in lines[i + 1 : i + 6]:
                fields = nxt.split()
                if len(fields) > 2 and fields[2] == pid and "Process: " in nxt:
                    if f"Process: {package}," in nxt:
                        found.append(line.strip())
                    break
    return found


@dataclass(frozen=True)
class Player:
    """One entry of Android's playback record (`dumpsys audio`, PlaybackActivityMonitor)."""

    piid: int
    uid: int
    state: str  # started, paused, stopped, idle, released, ...
    usage: str  # USAGE_ALARM, USAGE_MEDIA, ...
    muted: tuple[str, ...]  # why Android silences it: streamVolume, streamMute, master, ...; empty if not
    line: str


_PLAYER = re.compile(r"AudioPlaybackConfiguration piid:(\d+) .*?u/pid:(\d+)/-?\d+ state:(.+?) attr:")
_MUTE_REASONS = {"master", "streamVolume", "streamMute", "opPlayAudio", "clientVolume", "volumeShaper", "portVolume", "opControlAudio"}


def parse_players(dumpsys_audio: str) -> list[Player]:
    """Players as `dumpsys audio` lists them, e.g. (one line):
    AudioPlaybackConfiguration piid:63 deviceIds:[2] type:android.media.MediaPlayer u/pid:10190/2807
    state:started attr:AudioAttributes: usage=USAGE_ALARM content=CONTENT_TYPE_SONIFICATION ...
    sessionId:121 mutedState:none  FormatInfo{...}"""
    players = []
    for line in dumpsys_audio.splitlines():
        m = _PLAYER.search(line)
        if not m:
            continue
        usage = re.search(r"usage=(\w+)", line)
        muted: list[str] = []
        state_text = line.split("mutedState:", 1)
        if len(state_text) == 2:
            for token in state_text[1].split():
                if token not in _MUTE_REASONS:
                    break
                muted.append(token)
        players.append(Player(int(m.group(1)), int(m.group(2)), m.group(3).strip(), usage.group(1) if usage else "", tuple(muted), line.strip()))
    return players


def parse_package_uid(pm_output: str, package: str) -> int | None:
    """`pm list packages -U <package>` prints `package:<name> uid:<uid>` per (substring) match."""
    for line in pm_output.splitlines():
        m = re.match(r"package:(\S+) uid:(\d+)", line.strip())
        if m and m.group(1) == package:
            return int(m.group(2))
    return None


def find_node(nodes: list[UiNode], label: str) -> UiNode | None:
    """Exact text or content-description match, case-insensitive (buttons may be upper-cased)."""
    want = label.casefold()
    exact = [n for n in nodes if n.text.casefold() == want or n.desc.casefold() == want]
    exact = [n for n in exact if n.bounds[2] > n.bounds[0] and n.bounds[3] > n.bounds[1]]
    if not exact:
        return None
    clickable = [n for n in exact if n.clickable]
    return (clickable or exact)[0]


# ---------------------------------------------------------------- device wrapper


class Adb:
    def __init__(self, serial: str, adb: str = "adb", log_path: Path | None = None):
        self.serial = serial
        self.adb = adb
        self.log_path = log_path

    def _log(self, line: str) -> None:
        if self.log_path:
            with open(self.log_path, "a") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {line}\n")

    def run(self, *args: str, check: bool = True, timeout: float = 60) -> str:
        cmd = [self.adb, "-s", self.serial, *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        self._log(f"$ {' '.join(args)} -> {proc.returncode} {proc.stdout.strip()[:200]} {proc.stderr.strip()[:200]}")
        if check and proc.returncode != 0:
            raise DeviceStateError(f"adb {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
        return proc.stdout

    def shell(self, command: str, check: bool = True, timeout: float = 60) -> str:
        return self.run("shell", command, check=check, timeout=timeout)

    # ---------------------------------------------------------------- basics

    def wait_for_boot(self, timeout: float = 600) -> None:
        self.run("wait-for-device", timeout=timeout)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.shell("getprop sys.boot_completed", check=False).strip() == "1":
                return
            time.sleep(2)
        raise DeviceStateError("device did not finish booting")

    def prepare_for_tests(self) -> None:
        """Quieter, more deterministic UI: no animations or UI sounds that could pollute audio."""
        for key in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
            self.shell(f"settings put global {key} 0")
        self.shell("settings put system sound_effects_enabled 0")
        self.shell("settings put system lockscreen_sounds_enabled 0")
        self.shell("settings put system haptic_feedback_enabled 0")
        self.shell("settings put secure screensaver_enabled 0", check=False)
        self.shell("settings put system screen_off_timeout 1800000")
        # Slow emulators show "System UI isn't responding" and similar dialogs over everything.
        # Our own app's ANRs and crashes are still caught from logcat (see app_failures).
        self.shell("settings put global hide_error_dialogs 1", check=False)
        # Window blur (notification shade, dialogs) is drawn in software on the emulator and
        # starved its audio while the shade opened during an alarm.
        self.shell("wm disable-blur true", check=False)
        self.wait_until_settled()

    def wait_until_settled(self, timeout: float = 180, needed: int = 3) -> None:
        """Right after boot the system is still busy (dexopt, first-run jobs) and SystemUI may
        stop responding. Wait until a normal window has focus for `needed` checks in a row."""
        self.keyevent("KEYCODE_WAKEUP")
        self.home()
        deadline = time.time() + timeout
        streak, focus = 0, "unknown"
        while time.time() < deadline:
            self.dismiss_foreign_dialogs()
            focus = self.focused_window()
            if focus not in ("unknown", "null") and parse_blocking_dialog(focus) is None:
                streak += 1
                if streak >= needed:
                    self._log(f"settled: {focus}")
                    return
            else:
                streak = 0
            time.sleep(2)
        raise DeviceStateError(f"system did not settle within {timeout:.0f}s; focus: {focus}")

    def install(self, apk: Path) -> None:
        self.run("install", "-r", "-g", str(apk), timeout=300)

    def pidof(self, package: str) -> str | None:
        out = self.shell(f"pidof {package}", check=False).strip()
        return out or None

    def keyevent(self, key: str) -> None:
        self.shell(f"input keyevent {key}")

    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {x} {y}")

    def _am_start(self, args: str) -> None:
        # `am start` can exit 0 while reporting an error on stdout.
        out = self.shell(f"am start -W {args}")
        if re.search(r"^Error", out, re.MULTILINE):
            raise DeviceStateError(f"am start {args} failed: {out.strip()}")

    def start_activity(self, component: str, extra: str = "") -> None:
        self._am_start(f"-n {component} {extra}".strip())

    def open_uri(self, uri: str, component: str) -> None:
        self._am_start(f"-a android.intent.action.VIEW -d {shlex.quote(uri)} -n {component}")

    def grant(self, package: str, permission: str) -> None:
        self.shell(f"pm grant {package} {permission}")

    def appops_allow(self, package: str, op: str) -> None:
        self.shell(f"appops set {package} {op} allow")
        out = self.shell(f"appops get {package} {op}", check=False)
        if "allow" not in out:
            raise DeviceStateError(f"appop {op} not allowed: {out.strip()}")

    # ---------------------------------------------------------------- UI

    def ui_nodes(self, retries: int = 3) -> list[UiNode]:
        # Delete the previous dump first: after a failed dump, `cat` would return a stale screen.
        path = "/sdcard/balarm_ui.xml"
        last = ""
        for _ in range(retries):
            last = self.shell(f"rm -f {path}; uiautomator dump --compressed {path} 2>&1; cat {path} 2>/dev/null", check=False)
            if "<hierarchy" in last:
                return parse_ui_nodes(last)
            time.sleep(1)
        raise DeviceStateError(f"uiautomator dump failed: {last.strip()[-300:]}")

    def wait_for_node(self, label: str, timeout: float = 10) -> UiNode:
        deadline = time.time() + timeout
        while True:
            nodes = self.ui_nodes()
            node = find_node(nodes, label)
            if node:
                return node
            if time.time() >= deadline:
                raise DeviceStateError(f"no on-screen element labelled {label!r}; {self.describe_screen(nodes)}")
            if not self.dismiss_foreign_dialogs():
                time.sleep(0.5)

    def tap_label(self, label: str, timeout: float = 10) -> None:
        self.tap(*self.wait_for_node(label, timeout).center)

    def screen_size(self) -> tuple[int, int]:
        m = re.search(r"(\d+)x(\d+)\s*$", self.shell("wm size").strip())
        return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

    def scroll_down(self) -> None:
        """Drag the content up by about a third of the screen. Only on scrollable screens with no
        dialog open: a drag outside a dialog would dismiss it."""
        w, h = self.screen_size()
        self.shell(f"input swipe {w // 2} {h * 7 // 10} {w // 2} {h * 3 // 10} 400")
        time.sleep(0.5)

    def find_scrolling(self, label: str, max_scrolls: int = 4) -> UiNode:
        """uiautomator only reports what is on screen: scroll down until `label` shows."""
        for attempt in range(max_scrolls + 1):
            nodes = self.ui_nodes()
            node = find_node(nodes, label)
            if node:
                return node
            if attempt < max_scrolls:
                self.scroll_down()
        raise DeviceStateError(f"no element labelled {label!r}, even after scrolling; {self.describe_screen(nodes)}")

    def hold_label(self, label: str, hold_ms: int, timeout: float = 10) -> None:
        """Press and hold (a swipe that doesn't move)."""
        x, y = self.wait_for_node(label, timeout).center
        self.shell(f"input swipe {x} {y} {x} {y} {hold_ms}", timeout=hold_ms / 1000 + 30)

    def tap_resource(self, resource_id: str, timeout: float = 10) -> None:
        """Tap by view ID, e.g. android:id/button1 (a dialog's positive button), when the same
        label may also appear behind the dialog."""
        deadline = time.time() + timeout
        while True:
            nodes = self.ui_nodes()
            node = next((n for n in nodes if n.resource_id == resource_id and n.bounds[2] > n.bounds[0]), None)
            if node:
                self.tap(*node.center)
                return
            if time.time() >= deadline:
                raise DeviceStateError(f"no on-screen element with id {resource_id!r}; {self.describe_screen(nodes)}")
            time.sleep(0.5)

    def type_text(self, text: str) -> None:
        """Type into the focused field. `input text` needs spaces as %s."""
        self.shell("input text " + shlex.quote(text.replace(" ", "%s")))

    def dismiss_foreign_dialogs(self, own_package: str = PACKAGE) -> list[str]:
        """Close ANR/crash dialogs of other apps. One for our own app is a failure, never dismissed."""
        dismissed = []
        for _ in range(5):
            dialog = parse_blocking_dialog(self.focused_window())
            if dialog is None:
                break
            kind, package = dialog
            if package == own_package:
                raise DeviceStateError(f"{own_package}: Application {kind} dialog is showing")
            nodes = self.ui_nodes()
            button = find_node(nodes, "Wait") or find_node(nodes, "Close app") or find_node(nodes, "OK")
            if button:
                self.tap(*button.center)
            else:
                self.keyevent("KEYCODE_BACK")
            dismissed.append(f"{kind}: {package}")
            self._log(f"dismissed system dialog: {kind}: {package}")
            time.sleep(1)
        return dismissed

    def screenshot(self, path: Path) -> None:
        proc = subprocess.run([self.adb, "-s", self.serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=30)
        if proc.returncode == 0 and proc.stdout:
            path.write_bytes(proc.stdout)

    def focused_window(self) -> str:
        out = self.shell("dumpsys window", check=False)
        m = re.search(r"mCurrentFocus=(.*)", out)
        return m.group(1).strip() if m else "unknown"

    def describe_screen(self, nodes: list[UiNode] | None = None) -> str:
        """Focused window and visible labels, for failure messages."""
        if nodes is None:
            try:
                nodes = self.ui_nodes()
            except DeviceStateError as e:
                return f"focus: {self.focused_window()}; {e}"
        labels = [n.text or n.desc for n in nodes if (n.text or n.desc)]
        return f"focus: {self.focused_window()}; visible: {labels[:40]}"

    def expand_notifications(self) -> None:
        self.shell("cmd statusbar expand-notifications")

    def collapse_panels(self) -> None:
        self.shell("cmd statusbar collapse", check=False)

    # ---------------------------------------------------------------- screen & lock

    def wakefulness(self) -> str | None:
        return parse_wakefulness(self.shell("dumpsys power"))

    def keyguard_showing(self) -> bool | None:
        state = parse_keyguard_showing(self.shell("dumpsys activity activities"))
        return state if state is not None else parse_keyguard_showing(self.shell("dumpsys window"))

    def screen_off(self) -> None:
        if self.wakefulness() != "Asleep":
            self.keyevent("KEYCODE_SLEEP")
        self._wait(lambda: self.wakefulness() == "Asleep", "screen off")

    def wake_and_unlock(self) -> None:
        self.keyevent("KEYCODE_WAKEUP")
        self._wait(lambda: self.wakefulness() == "Awake", "screen on")
        self.shell("wm dismiss-keyguard", check=False)
        self._wait(lambda: self.keyguard_showing() is not True, "keyguard dismissed", timeout=10)

    def wake(self) -> None:
        self.keyevent("KEYCODE_WAKEUP")
        self._wait(lambda: self.wakefulness() == "Awake", "screen on")

    # ---------------------------------------------------------------- audio

    def ringer_mode(self) -> int | None:
        return parse_last_int(self.shell("settings get global mode_ringer"))

    def set_ringer_mode(self, mode: str) -> None:
        self.shell(f"cmd audio set-ringer-mode {mode}")
        self._wait(lambda: self.ringer_mode() == RINGER_MODES[mode], f"ringer mode {mode}")

    def stream_volume(self, stream: int = STREAM_ALARM) -> int:
        value = parse_last_int(self.shell(f"cmd audio get-stream-volume {stream}"))
        if value is None:
            raise DeviceStateError("could not read stream volume")
        return value

    def package_uid(self, package: str = PACKAGE) -> int:
        uid = parse_package_uid(self.shell(f"pm list packages -U {package}"), package)
        if uid is None:
            raise DeviceStateError(f"{package} is not installed")
        return uid

    def audio_players(self) -> list[Player]:
        """Android's own record of every player: which app, its state, usage and mute reasons."""
        out = self.shell("dumpsys audio | grep 'AudioPlaybackConfiguration piid:'", check=False)
        return parse_players(out)

    def stream_min_max(self, stream: int = STREAM_ALARM) -> tuple[int, int]:
        lo = parse_last_int(self.shell(f"cmd audio get-min-volume {stream}"))
        hi = parse_last_int(self.shell(f"cmd audio get-max-volume {stream}"))
        if lo is None or hi is None:
            raise DeviceStateError("could not read stream volume range")
        return lo, hi

    def set_stream_volume(self, index: int, stream: int = STREAM_ALARM) -> int:
        """Sets the volume and returns what the device actually applied (it may clamp to its minimum)."""
        self.shell(f"cmd audio set-volume {stream} {index}")
        lo, hi = self.stream_min_max(stream)
        expected = min(max(index, lo), hi)
        self._wait(lambda: self.stream_volume(stream) == expected, f"stream {stream} volume {expected}")
        return expected

    def set_dnd(self, mode: str) -> None:
        self.shell(f"cmd notification set_dnd {mode}")

    # ---------------------------------------------------------------- power

    def deep_idle_state(self) -> str:
        return self.shell("dumpsys deviceidle get deep", check=False).strip()

    def force_doze(self) -> None:
        self.shell("dumpsys battery unplug")
        self.screen_off()
        self.shell("dumpsys deviceidle force-idle deep")
        self._wait(lambda: self.deep_idle_state() == "IDLE", "deep Doze (IDLE)")

    def unforce_doze(self) -> None:
        self.shell("dumpsys deviceidle unforce", check=False)
        self.shell("dumpsys battery reset", check=False)

    def set_standby_bucket(self, package: str, bucket: str) -> None:
        self.shell(f"am set-standby-bucket {package} {bucket}")

    # ---------------------------------------------------------------- app process

    def home(self) -> None:
        self.keyevent("KEYCODE_HOME")

    def kill_background(self, package: str) -> None:
        """Kill the process the way the OS would, without force-stopping the package."""
        self.home()
        time.sleep(1)
        self.shell(f"am kill {package}")
        self._wait(lambda: self.pidof(package) is None, f"{package} process gone")

    def force_stop(self, package: str) -> None:
        self.shell(f"am force-stop {package}")

    # ---------------------------------------------------------------- network

    def reverse(self, port: int) -> None:
        """Device 127.0.0.1:port -> host 127.0.0.1:port, carried over the adb connection."""
        self.run("reverse", f"tcp:{port}", f"tcp:{port}")

    def network_summary(self) -> str:
        return self.shell("ip -4 addr show; ip -4 route; settings get global http_proxy", check=False)

    # ---------------------------------------------------------------- logs

    def logcat_clear(self) -> None:
        self.run("logcat", "-c", check=False)

    def logcat(self, filter_spec: str = "*:I") -> str:
        return self.run("logcat", "-d", "-v", "threadtime", filter_spec, check=False, timeout=60)

    def app_log(self) -> str:
        """The app's own lines plus Firebase and WorkManager, which explain push registration."""
        return self.run("logcat", "-d", "-v", "threadtime", *APP_LOG_TAGS, check=False, timeout=60)

    def _wait(self, predicate, what: str, timeout: float = 15, interval: float = 0.5) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if predicate():
                    return
            except DeviceStateError:
                pass
            time.sleep(interval)
        raise DeviceStateError(f"device did not reach state: {what}")
