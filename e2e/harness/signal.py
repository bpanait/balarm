"""Detect the Balarm alarm in captured audio.

The template is one period of the app's own alarm WAV. Detection uses windowed,
normalized cross-correlation plus an RMS floor, so loud noise, silence or a different
tone does not count as the alarm. Pure numpy/scipy: tested offline in e2e/unit.
"""

from __future__ import annotations

import bisect

import threading
from dataclasses import dataclass
from math import gcd
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import fftconvolve, resample_poly

RATE = 16_000
PERIOD_SECONDS = 1.5  # must match tools/make_alarm_wav.py (checked by a unit test)
DEFAULT_NCC_THRESHOLD = 0.5
DEFAULT_MIN_RMS_DBFS = -50.0
SILENCE_DBFS = -55.0
FRAME_SECONDS = 0.05


def to_float(data: np.ndarray) -> np.ndarray:
    if data.dtype == np.int16:
        data = data.astype(np.float32) / 32768.0
    elif data.dtype == np.uint8:
        data = (data.astype(np.float32) - 128.0) / 128.0
    else:
        data = data.astype(np.float32)
    if data.ndim == 2:
        data = data.mean(axis=1)
    return data


def resample(x: np.ndarray, src_rate: int, dst_rate: int = RATE) -> np.ndarray:
    if src_rate == dst_rate:
        return x.astype(np.float32)
    g = gcd(src_rate, dst_rate)
    return resample_poly(x, dst_rate // g, src_rate // g).astype(np.float32)


def load_wav(path: Path | str, rate: int = RATE) -> np.ndarray:
    src_rate, data = wavfile.read(str(path))
    return resample(to_float(data), src_rate, rate)


def save_wav(path: Path | str, x: np.ndarray, rate: int = RATE) -> None:
    pcm = np.clip(np.asarray(x, dtype=np.float32), -1.0, 1.0)
    wavfile.write(str(path), rate, (pcm * 32767).astype(np.int16))


def rms_dbfs(x: np.ndarray) -> float:
    if len(x) == 0:
        return -120.0
    return float(20 * np.log10(np.sqrt(np.mean(np.square(x, dtype=np.float64))) + 1e-9))


def load_template(path: Path | str, rate: int = RATE) -> np.ndarray:
    full = load_wav(path, rate)
    return full[: round(PERIOD_SECONDS * rate)]


def ncc(signal: np.ndarray, template: np.ndarray, min_rms_dbfs: float = DEFAULT_MIN_RMS_DBFS) -> np.ndarray:
    """|normalized cross-correlation| at every full-overlap lag. Quiet windows score 0."""
    n = len(template)
    if len(signal) < n:
        return np.zeros(0, dtype=np.float32)
    s = signal.astype(np.float64)
    t = template.astype(np.float64)
    t = t - t.mean()
    num = fftconvolve(s, t[::-1], mode="valid")
    sq = np.concatenate(([0.0], np.cumsum(s * s)))
    energy = sq[n:] - sq[:-n]
    den = np.sqrt(np.maximum(energy, 1e-12)) * np.linalg.norm(t)
    out = np.abs(num) / den
    floor = n * (10 ** (min_rms_dbfs / 20)) ** 2
    out[energy < floor] = 0.0
    return out.astype(np.float32)


@dataclass(frozen=True)
class Match:
    index: int  # sample index where the matched period starts
    score: float


def first_match(signal: np.ndarray, template: np.ndarray, threshold: float = DEFAULT_NCC_THRESHOLD) -> Match | None:
    scores = ncc(signal, template)
    hits = np.flatnonzero(scores >= threshold)
    if len(hits) == 0:
        return None
    # Refine to the best-aligned lag within one period of the first hit.
    start = hits[0]
    window = scores[start : start + len(template)]
    best = start + int(np.argmax(window))
    return Match(best, float(scores[best]))


def best_score(signal: np.ndarray, template: np.ndarray) -> float:
    scores = ncc(signal, template)
    return float(scores.max()) if len(scores) else 0.0


def frame_rms_dbfs(x: np.ndarray, rate: int = RATE, frame_seconds: float = FRAME_SECONDS) -> np.ndarray:
    n = max(1, round(frame_seconds * rate))
    usable = len(x) // n * n
    if usable == 0:
        return np.zeros(0)
    frames = x[:usable].reshape(-1, n).astype(np.float64)
    return 20 * np.log10(np.sqrt(np.mean(frames * frames, axis=1)) + 1e-9)


class Timeline:
    """Captured audio with a wall-clock time for every sample.

    The emulator sends packets only while the guest produces audio, so a long gap between
    timestamps is silence and is zero-filled. While a sound plays the stream is continuous
    (pauses inside the alarm pattern are zero samples, not missing packets), but on a loaded
    host packets arrive in bursts with jittery timestamps and the stream can carry fewer
    samples than wall time. So:

    - samples stay contiguous across gaps up to GAP_FILL_SECONDS (holes would break matching);
    - each packet keeps its own timestamp, and time <-> index mapping goes through those
      anchors, so a timing error is bounded by one packet's jitter instead of accumulating.

    `stats` counts what happened, for diagnosing a weak match or odd timing without the WAV.
    """

    GAP_FILL_SECONDS = 0.25

    def __init__(self, rate: int = RATE):
        self.rate = rate
        self.start_us: int | None = None
        self._chunks: list[np.ndarray] = []
        self._length = 0
        self._cache: np.ndarray | None = None
        self._anchor_index: list[int] = []  # first sample index of each chunk
        self._anchor_time: list[float] = []  # epoch seconds of that sample (non-decreasing)
        self.lock = threading.Lock()
        self.stats = {"packets": 0, "gaps_filled": 0, "filled_s": 0.0, "jitter_late_max_s": 0.0, "ahead_max_s": 0.0, "unfilled_s": 0.0}

    def _end_time_locked(self) -> float:
        if not self._anchor_index:
            return self.start_us / 1e6 if self.start_us is not None else 0.0
        return self._anchor_time[-1] + (self._length - self._anchor_index[-1]) / self.rate

    def _append_locked(self, when: float, samples: np.ndarray) -> None:
        if self._anchor_time:
            when = max(when, self._anchor_time[-1])
        self._anchor_index.append(self._length)
        self._anchor_time.append(when)
        self._chunks.append(samples)
        self._length += len(samples)

    def add(self, timestamp_us: int, samples: np.ndarray) -> None:
        with self.lock:
            stamp = timestamp_us / 1e6
            if self.start_us is None:
                self.start_us = timestamp_us
            st = self.stats
            st["packets"] += 1
            gap = stamp - self._end_time_locked() if self._anchor_index else 0.0
            if gap > self.GAP_FILL_SECONDS:
                fill = round(gap * self.rate)
                self._append_locked(self._end_time_locked(), np.zeros(fill, dtype=np.float32))
                st["gaps_filled"] += 1
                st["filled_s"] = round(st["filled_s"] + gap, 3)
            elif gap > 0:
                st["jitter_late_max_s"] = max(st["jitter_late_max_s"], round(gap, 3))
                st["unfilled_s"] = round(st["unfilled_s"] + gap, 3)
            elif gap < 0:
                st["ahead_max_s"] = max(st["ahead_max_s"], round(-gap, 3))
            self._append_locked(stamp, samples.astype(np.float32))
            self._cache = None

    @property
    def length(self) -> int:
        return self._length

    def samples(self) -> np.ndarray:
        with self.lock:
            if self._cache is None:
                self._cache = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
            return self._cache

    def time_of(self, index: int) -> float:
        """Epoch seconds of a sample index (indexes past the end extrapolate from the last packet)."""
        assert self.start_us is not None
        with self.lock:
            if not self._anchor_index:
                return self.start_us / 1e6 + index / self.rate
            k = max(0, bisect.bisect_right(self._anchor_index, index) - 1)
            return self._anchor_time[k] + (index - self._anchor_index[k]) / self.rate

    def index_of(self, epoch_seconds: float) -> int:
        """First sample at or after `epoch_seconds`."""
        if self.start_us is None:
            return 0
        with self.lock:
            if not self._anchor_index:
                return 0
            k = bisect.bisect_right(self._anchor_time, epoch_seconds) - 1
            if k < 0:
                return 0
            i = self._anchor_index[k] + round((epoch_seconds - self._anchor_time[k]) * self.rate)
            limit = self._anchor_index[k + 1] if k + 1 < len(self._anchor_index) else self._length
            return max(self._anchor_index[k], min(i, limit))

    def end_time(self) -> float | None:
        if self.start_us is None:
            return None
        with self.lock:
            return self._end_time_locked()

    def window(self, t0: float, t1: float | None = None) -> tuple[int, np.ndarray]:
        x = self.samples()
        i0 = min(self.index_of(t0), len(x))
        i1 = len(x) if t1 is None else min(self.index_of(t1), len(x))
        return i0, x[i0:i1]


def last_loud_time(timeline: Timeline, after: float, silence_dbfs: float = SILENCE_DBFS) -> float | None:
    """Epoch time at which the last non-silent 50 ms frame after `after` ends."""
    i0, x = timeline.window(after)
    levels = frame_rms_dbfs(x, timeline.rate)
    loud = np.flatnonzero(levels > silence_dbfs)
    if len(loud) == 0:
        return None
    frame = round(FRAME_SECONDS * timeline.rate)
    return timeline.time_of(i0 + (int(loud[-1]) + 1) * frame)
