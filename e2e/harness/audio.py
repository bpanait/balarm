"""Capture the emulator's virtual speaker over gRPC and answer questions about the alarm.

Tests combine this with Android's own playback record (Phone.assert_ringing), never with the
app's report of itself. The audio answers what Android's record cannot: that the alarm's
sounds came out, when they started and stopped, and that they did not drop out. Recognition
tolerates the emulator's stutter (see signal.hear_alarm). A capture problem raises
CaptureError, so pytest reports it as an infrastructure ERROR, not a pass.
"""

from __future__ import annotations

import statistics
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import grpc
import numpy as np

from . import ALARM_WAV, emulator_grpc
from .signal import (
    HEARD_SPAN_SECONDS,
    MAX_PAUSE_SECONDS,
    RATE,
    SEQUENCE,
    Timeline,
    alarm_sounds,
    best_score,
    hear_alarm,
    heard_windows,
    last_loud_time,
    load_template,
    longest_silence,
    rms_dbfs,
    save_wav,
)


class CaptureError(RuntimeError):
    """The capture path itself is broken; results would be meaningless."""


@dataclass(frozen=True)
class Onset:
    epoch: float  # when the alarm's sound began
    confirmed: float  # when its four sounds had been heard in order
    periods: int  # complete periods heard so far


class AudioCapture:
    def __init__(self, target: str = "127.0.0.1:8554", template_path: Path = ALARM_WAV):
        self.target = target
        self.template = load_template(template_path)
        self.timeline = Timeline(RATE)
        self.packets = 0
        self.last_packet_wall = 0.0
        self.error: BaseException | None = None
        self.clock_offset = 0.0  # added to packet timestamps if they are not host epoch time
        self._offsets: list[float] = []
        self._call = None
        self._thread: threading.Thread | None = None
        self._stopping = False

    # ------------------------------------------------------------------ lifecycle

    def start(self, connect_timeout: float = 10.0) -> "AudioCapture":
        pb2, pb2_grpc = emulator_grpc.load()
        channel = grpc.insecure_channel(self.target)
        try:
            grpc.channel_ready_future(channel).result(timeout=connect_timeout)
        except grpc.FutureTimeoutError as exc:
            raise CaptureError(f"emulator gRPC endpoint {self.target} not reachable") from exc
        stub = pb2_grpc.EmulatorControllerStub(channel)
        fmt = pb2.AudioFormat(
            samplingRate=RATE,
            channels=pb2.AudioFormat.Mono,
            format=pb2.AudioFormat.AUD_FMT_S16,
        )
        self._call = stub.streamAudio(fmt)
        self._thread = threading.Thread(target=self._read, name="audio-capture", daemon=True)
        self._thread.start()
        return self

    def _read(self) -> None:
        try:
            for packet in self._call:
                now = time.time()
                samples = np.frombuffer(packet.audio, dtype="<i2").astype(np.float32) / 32768.0
                ts = packet.timestamp / 1e6
                if len(self._offsets) < 20:
                    self._offsets.append(now - ts)
                    med = statistics.median(self._offsets)
                    # Use packet timestamps as-is when they are host epoch time (the documented case).
                    self.clock_offset = med if abs(med) > 1.0 else 0.0
                self.timeline.add(round((ts + self.clock_offset) * 1e6), samples)
                self.packets += 1
                self.last_packet_wall = now
        except grpc.RpcError as exc:
            if not self._stopping:
                self.error = exc
        except Exception as exc:  # pragma: no cover - surfaced through require_healthy
            self.error = exc

    def stop(self) -> None:
        self._stopping = True
        if self._call is not None:
            self._call.cancel()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def require_healthy(self) -> None:
        if self.error is not None:
            raise CaptureError(f"audio stream failed: {self.error}")
        if self._thread is None or not self._thread.is_alive():
            raise CaptureError("audio capture thread is not running")

    # ------------------------------------------------------------------ queries

    def describe(self, x: np.ndarray) -> str:
        """What was heard in `x`, for failure messages."""
        sounds = alarm_sounds(x)
        heard = {k: round(sum(s.end - s.start for s in sounds if s.kind == k), 2) for k in SEQUENCE}
        return (
            f"{len(x) / RATE:.1f}s of audio at {rms_dbfs(x):.0f} dBFS; seconds of each alarm sound {heard}; "
            f"waveform score {best_score(x, self.template):.2f}; timeline {self.timeline.stats}"
        )

    def wait_for_alarm(self, after: float, timeout: float) -> Onset:
        """Block until the alarm is heard after `after` (epoch seconds)."""
        deadline = time.time() + timeout
        while True:
            self.require_healthy()
            i0, x = self.timeline.window(after)
            heard = hear_alarm(x)
            if heard is not None:
                return Onset(
                    self.timeline.time_of(i0 + round(heard.onset * RATE)),
                    self.timeline.time_of(i0 + round(heard.confirmed * RATE)),
                    heard.periods,
                )
            if time.time() >= deadline:
                raise AssertionError(f"alarm not heard within {timeout:.1f}s: {self.describe(x)}")
            time.sleep(0.2)

    def pattern_score(self, t0: float, t1: float) -> float:
        """Best waveform match in [t0, t1]: how cleanly the alarm came through. A diagnostic of
        the emulator's audio quality, never pass/fail (stutter lowers it while the alarm plays)."""
        _, x = self.timeline.window(t0, t1)
        return best_score(x, self.template)

    def assert_no_alarm(self, seconds: float) -> dict:
        """Listen for `seconds` and fail if the alarm is heard."""
        t0 = time.time()
        time.sleep(seconds)
        self.require_healthy()
        _, x = self.timeline.window(t0, time.time())
        assert hear_alarm(x) is None, f"unexpected alarm: {self.describe(x)}"
        return {"pattern_score": best_score(x, self.template), "level_dbfs": round(rms_dbfs(x), 1)}

    def assert_present(self, start: float, end: float) -> dict:
        """Wait until `end`, then require the alarm throughout [start, end] (epoch seconds): heard
        in every window of two periods, stepping one period, and no silence longer than
        MAX_PAUSE_SECONDS."""
        while time.time() < end + 0.3:
            time.sleep(0.1)
        self.require_healthy()
        _, x = self.timeline.window(start, end)
        windows = heard_windows(x)
        pause = longest_silence(x)
        facts = {"windows_heard": f"{sum(windows)}/{len(windows)}", "longest_pause": round(pause, 2)}
        assert all(windows), f"alarm not heard in every {HEARD_SPAN_SECONDS:.0f}s window ({facts}): {self.describe(x)}"
        assert pause < MAX_PAUSE_SECONDS, f"sound dropped out for {pause:.2f}s ({facts})"
        return facts

    def wait_for_stop(self, after: float, timeout: float, quiet: float = 0.8) -> float:
        """Block until audio after `after` has been silent for `quiet` seconds; return when sound ended.
        `quiet` exceeds the pattern's own 0.4 s pause plus a possible loop gap."""
        deadline = time.time() + timeout + quiet
        while True:
            self.require_healthy()
            now = time.time()
            ended = last_loud_time(self.timeline, after)
            stop_at = ended if ended is not None else after
            timeline_end = self.timeline.end_time() or 0.0
            silent_long_enough = (timeline_end >= stop_at + quiet) or (now - self.last_packet_wall >= quiet and now >= stop_at + quiet)
            if silent_long_enough:
                return stop_at
            if now >= deadline:
                raise AssertionError(f"audio still present {timeout:.1f}s after {after:.3f}")
            time.sleep(0.1)

    def save(self, path: Path, t0: float | None = None, t1: float | None = None) -> None:
        if self.timeline.start_us is None:
            return
        _, x = self.timeline.window(t0 if t0 is not None else self.timeline.time_of(0), t1)
        path.parent.mkdir(parents=True, exist_ok=True)
        save_wav(path, x)
