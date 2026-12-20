"""Offline checks of the alarm listener (signal.hear_alarm), which decides whether the alarm was
heard in E2E runs. Includes two real CI captures and the negative controls."""

from __future__ import annotations

import gzip
import importlib.util
import io
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import resample_poly

from harness import ALARM_WAV, REPO_ROOT
from harness.signal import (
    HEARD_SPAN_SECONDS,
    MAX_PAUSE_SECONDS,
    PERIOD_SECONDS,
    RATE,
    SEQUENCE,
    SWEEP_RANGE_HZ,
    TONE_HZ,
    alarm_sounds,
    frame_rms_dbfs,
    hear_alarm,
    heard_windows,
    load_wav,
    longest_silence,
    sound_run_start,
    to_float,
)

DATA = Path(__file__).parent / "data"
rng = np.random.default_rng(4321)


@pytest.fixture(scope="module")
def alarm() -> np.ndarray:
    return load_wav(ALARM_WAV)  # three periods


def silence(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * RATE), dtype=np.float32)


def noise(seconds: float, dbfs: float) -> np.ndarray:
    return (rng.standard_normal(round(seconds * RATE)) * 10 ** (dbfs / 20)).astype(np.float32)


def tone(seconds: float, freq: float, amp: float = 0.5) -> np.ndarray:
    t = np.arange(round(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def sweep(seconds: float, f0: float, f1: float, amp: float = 0.5) -> np.ndarray:
    t = np.arange(round(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * (f0 * t + (f1 - f0) * t * t / (2 * seconds)))).astype(np.float32)


def holes(x: np.ndarray, lost: float, hole_s: tuple[float, float], seed: int) -> np.ndarray:
    """Zero out about `lost` of `x` in holes, as the emulator's lost packets look once zero-filled."""
    r = np.random.default_rng(seed)
    out = x.copy()
    i = 0
    while i < len(out):
        n = round(r.uniform(*hole_s) * RATE)
        keep = round(n * (1 - lost) / lost)
        out[i + keep : i + keep + n] = 0
        i += keep + n
    return out


def underrun(x: np.ndarray, every_s: float, hole_s: tuple[float, float], seed: int = 3) -> np.ndarray:
    """Guest-side underruns: silence is inserted and the sound resumes where it left off."""
    r = np.random.default_rng(seed)
    out, i = [], 0
    step = round(every_s * RATE)
    while i < len(x):
        n = int(r.integers(step // 2, step * 3 // 2))
        out.append(x[i : i + n])
        out.append(np.zeros(round(r.uniform(*hole_s) * RATE), dtype=np.float32))
        i += n
    return np.concatenate(out)


def ci_capture(name: str) -> np.ndarray:
    rate, data = wavfile.read(io.BytesIO(gzip.decompress((DATA / f"{name}.wav.gz").read_bytes())))
    assert rate == RATE
    return to_float(data)


def sound_span(x: np.ndarray) -> tuple[float, float]:
    loud = np.flatnonzero(frame_rms_dbfs(x) > -55)
    return loud[0] * 0.05, (loud[-1] + 1) * 0.05


# ---------------------------------------------------------------- the alarm's sounds


def test_sounds_match_generator():
    spec = importlib.util.spec_from_file_location("make_alarm_wav", REPO_ROOT / "tools/make_alarm_wav.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    kinds = []
    for _start, _end, kind, f0, f1 in gen.SEGMENTS:
        if kind == "tone":
            kinds.append({hz: k for k, hz in TONE_HZ.items()}[f0])
        else:
            kinds.append("U" if f1 > f0 else "D")
            assert SWEEP_RANGE_HZ[0] <= min(f0, f1) and max(f0, f1) <= SWEEP_RANGE_HZ[1]
    assert "".join(kinds) == SEQUENCE


def test_finds_each_sound_in_order(alarm):
    sounds = alarm_sounds(alarm[: round(PERIOD_SECONDS * RATE)])
    assert "".join(s.kind for s in sounds) == SEQUENCE
    starts = [s.start for s in sounds]
    assert starts == pytest.approx([0.0, 0.36, 0.58, 0.80], abs=0.05)


# ---------------------------------------------------------------- heard


def test_hears_clean_alarm(alarm):
    h = hear_alarm(np.concatenate([silence(2.0), alarm, silence(1.0)]))
    assert h is not None and h.periods == 3
    assert h.onset == pytest.approx(2.0, abs=0.05)
    assert 2.0 + 1.0 <= h.confirmed <= 2.0 + 1.2  # once the first falling sweep has played


@pytest.mark.parametrize("gain_db", [0, -30])
def test_hears_alarm_at_any_audible_level(alarm, gain_db):
    assert hear_alarm(alarm * 10 ** (gain_db / 20)) is not None


def test_hears_inverted_polarity(alarm):
    assert hear_alarm(-alarm) is not None


def test_hears_alarm_over_background_noise(alarm):
    x = np.concatenate([silence(1.0), alarm * 10 ** (-10 / 20), silence(1.0)])
    assert hear_alarm(x + noise(len(x) / RATE, -40)) is not None


def test_hears_alarm_through_guest_underruns(alarm):
    """Inserted silence moves later sounds and splits sounds in two: what broke the old matcher."""
    h = hear_alarm(np.concatenate([silence(1.0), underrun(alarm, every_s=0.25, hole_s=(0.02, 0.06)), silence(1.0)]))
    assert h is not None and h.periods >= 2
    assert h.onset == pytest.approx(1.0, abs=0.05)


def test_hears_alarm_with_a_quarter_lost(alarm):
    assert all(heard_windows(holes(alarm, lost=0.25, hole_s=(0.01, 0.08), seed=1)))


@pytest.mark.parametrize(
    "lost, hole_s",
    [(0.6, (0.01, 0.08)), (0.6, (0.02, 0.24)), (0.7, (0.02, 0.24)), (0.5, (0.005, 0.03))],
    ids=["60%-short-holes", "60%-long-holes", "70%-long-holes", "50%-tiny-fragments"],
)
@pytest.mark.parametrize("seed", range(3))
def test_hears_alarm_with_most_of_it_lost(alarm, lost, hole_s, seed):
    """2-core CI: more than half the audio lost in the first seconds. Heard within two periods."""
    x = np.concatenate([silence(1.0), holes(alarm, lost=lost, hole_s=hole_s, seed=seed)])
    h = hear_alarm(x)
    assert h is not None and h.confirmed - h.onset <= HEARD_SPAN_SECONDS


def test_ci_capture_shredded_start_is_heard():
    """Real 2-core capture: the first 3 s of the alarm arrived in fragments as the shade opened."""
    x = ci_capture("ci-2core-alarm-start-shredded")
    start, _ = sound_span(x)
    h = hear_alarm(x)
    assert h is not None
    assert h.onset == pytest.approx(start, abs=0.06)
    assert h.confirmed - h.onset <= HEARD_SPAN_SECONDS
    assert all(heard_windows(x[round(h.onset * RATE) :]))


def test_ci_capture_full_ring_heard_throughout():
    """Real 4-core capture of the 10 s local test alarm: heard in every window, no dropout."""
    x = ci_capture("ci-4core-full-ring")
    start, end = sound_span(x)
    h = hear_alarm(x)
    assert h is not None and h.periods >= 6
    assert h.onset == pytest.approx(start, abs=0.06)
    ringing = x[round(start * RATE) : round(end * RATE)]
    assert all(heard_windows(ringing)) and len(heard_windows(ringing)) >= 5
    assert longest_silence(ringing) < MAX_PAUSE_SECONDS
    assert end - start == pytest.approx(10.0, abs=0.5)


# ---------------------------------------------------------------- not heard


def test_negative_silence_and_noise():
    assert hear_alarm(silence(5)) is None
    assert hear_alarm(noise(5, -6)) is None


def test_negative_muted_output(alarm):
    assert hear_alarm(alarm * 10 ** (-80 / 20)) is None


def test_negative_tones_without_sweeps():
    """Notification-like: the alarm's two tones, repeated, but no sweeps."""
    beep = np.concatenate([tone(0.16, TONE_HZ["A"]), silence(0.06), tone(0.16, TONE_HZ["B"]), silence(0.5)])
    assert hear_alarm(np.tile(beep, 5)) is None


def test_negative_sweeps_without_tones():
    whoop = np.concatenate([sweep(0.3, 600, 2400), silence(0.5), sweep(0.3, 2400, 800), silence(0.4)])
    assert hear_alarm(np.tile(whoop, 4)) is None


def test_negative_melody_with_the_alarm_notes():
    notes = [523.3, 659.3, 784.0, TONE_HZ["A"], TONE_HZ["B"], 880.0, 1318.5]
    x = np.concatenate([np.concatenate([tone(0.2, notes[i % len(notes)]), silence(0.05)]) for i in range(40)])
    assert hear_alarm(x) is None


def test_negative_a_different_alarm_sound(alarm):
    """The same pattern at another pitch (a different sound file) is not our alarm."""
    assert hear_alarm(resample_poly(alarm, 10, 11).astype(np.float32)) is None


@pytest.mark.parametrize("missing", range(4))
def test_negative_one_sound_missing(alarm, missing):
    period = alarm[: round(PERIOD_SECONDS * RATE)].copy()
    spans = [(0.00, 0.30), (0.36, 0.52), (0.58, 0.74), (0.80, 1.10)]
    a, b = spans[missing]
    period[round(a * RATE) : round(b * RATE)] = 0
    assert hear_alarm(np.tile(period, 4)) is None


def test_negative_tones_swapped_in_a_single_period(alarm):
    period = alarm[: round(PERIOD_SECONDS * RATE)]
    cut = lambda a, b: period[round(a * RATE) : round(b * RATE)]  # noqa: E731
    swapped = np.concatenate([cut(0.0, 0.36), cut(0.58, 0.74), silence(0.06), cut(0.36, 0.52), silence(0.06), cut(0.80, 1.5)])
    assert hear_alarm(swapped) is None


# ---------------------------------------------------------------- timing helpers


def test_sound_run_start_bridges_short_pauses(alarm):
    x = np.concatenate([silence(1.0), alarm, silence(2.0), alarm])
    # Inside the second alarm: its run starts after the 2 s gap, not at the first alarm.
    second = 1.0 + 4.5 + 2.0
    assert sound_run_start(x, second + 2.0) == pytest.approx(second, abs=0.06)
    # The pattern's own 0.4 s pause does not split a run.
    assert sound_run_start(x, 1.0 + 1.6) == pytest.approx(1.0, abs=0.06)


def test_longest_silence(alarm):
    assert longest_silence(alarm[: round(4.0 * RATE)]) == pytest.approx(0.4, abs=0.06)
    assert longest_silence(np.concatenate([alarm, silence(1.0), alarm])) >= 1.0
