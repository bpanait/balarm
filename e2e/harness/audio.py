"""Capture the emulator's virtual speaker over gRPC and answer questions about the alarm.

Ground truth is the audio signal, never the app's own playback report. A capture
problem raises CaptureError, so pytest reports it as an infrastructure ERROR, not a pass.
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
    DEFAULT_NCC_THRESHOLD,
    PERIOD_SECONDS,
    RATE,
    Timeline,
    best_score,
    first_match,
    last_loud_time,
    load_template,
    rms_dbfs,
    save_wav,
)


class CaptureError(RuntimeError):
    """The capture path itself is broken; results would be meaningless."""


@dataclass(frozen=True)
class Onset:
    epoch: float
    score: float


class AudioCapture:
    def __init__(self, target: str = "127.0.0.1:8554", template_path: Path = ALARM_WAV, threshold: float = DEFAULT_NCC_THRESHOLD):
        self.target = target
        self.template = load_template(template_path)
        self.threshold = threshold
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

    def wait_for_alarm(self, after: float, timeout: float) -> Onset:
        """Block until the alarm pattern appears after `after` (epoch seconds)."""
        deadline = time.time() + timeout
        while True:
            self.require_healthy()
            i0, x = self.timeline.window(after)
            match = first_match(x, self.template, self.threshold)
            if match is not None:
                return Onset(self.timeline.time_of(i0 + match.index), match.score)
            if time.time() >= deadline:
                raise AssertionError(
                    f"alarm not heard within {timeout:.1f}s (best score {best_score(x, self.template):.2f}, "
                    f"{len(x) / RATE:.1f}s of audio at {rms_dbfs(x):.0f} dBFS; timeline {self.timeline.stats})"
                )
            time.sleep(0.2)

    def score_between(self, t0: float, t1: float) -> float:
        """Best match in [t0, t1], widened to at least one pattern period of samples: the stream
        can carry slightly fewer samples than wall time, and a shorter window cannot match."""
        x = self.timeline.samples()
        i0 = self.timeline.index_of(t0)
        i1 = max(self.timeline.index_of(t1), i0 + len(self.template))
        return best_score(x[i0 : min(i1, len(x))], self.template)

    def assert_no_alarm(self, seconds: float) -> float:
        """Listen for `seconds` and fail if the alarm pattern appears."""
        t0 = time.time()
        time.sleep(seconds)
        self.require_healthy()
        score = self.score_between(t0, time.time())
        assert score < self.threshold, f"unexpected alarm signal (score {score:.2f})"
        return score

    def assert_present(self, start: float, seconds: float) -> list[float]:
        """Wait until `start + seconds`, then require the pattern in every 2-period window."""
        end = start + seconds
        while time.time() < end + 0.3:
            time.sleep(0.1)
        self.require_healthy()
        span = 2 * PERIOD_SECONDS
        scores = []
        t = start
        while t + span <= end + 1e-6:
            scores.append(self.score_between(t, t + span))
            t += PERIOD_SECONDS
        if not scores:
            scores.append(self.score_between(start, end))
        assert min(scores) >= self.threshold, f"alarm signal dropped out: window scores {[round(s, 2) for s in scores]}"
        return scores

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
