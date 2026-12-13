"""Offline checks of the alarm detector, including the negative controls from the design doc."""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from harness import ALARM_WAV, REPO_ROOT
from harness.signal import (
    PERIOD_SECONDS,
    RATE,
    Timeline,
    best_score,
    first_match,
    last_loud_time,
    load_template,
    load_wav,
)

rng = np.random.default_rng(1234)


@pytest.fixture(scope="module")
def alarm() -> np.ndarray:
    return load_wav(ALARM_WAV)


@pytest.fixture(scope="module")
def template() -> np.ndarray:
    return load_template(ALARM_WAV)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * RATE), dtype=np.float32)


def noise(seconds: float, dbfs: float) -> np.ndarray:
    return (rng.standard_normal(round(seconds * RATE)) * 10 ** (dbfs / 20)).astype(np.float32)


def tone(seconds: float, freq: float, amp: float = 0.5) -> np.ndarray:
    t = np.arange(round(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_period_matches_generator():
    spec = importlib.util.spec_from_file_location("gen", REPO_ROOT / "tools/make_alarm_wav.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert gen.PERIOD_SECONDS == PERIOD_SECONDS


def test_asset_is_periodic(alarm, template):
    period = round(PERIOD_SECONDS * RATE)
    assert len(alarm) == 3 * period
    np.testing.assert_allclose(alarm[period : 2 * period], template, atol=2e-3)


def test_detects_onset_position(alarm, template):
    x = np.concatenate([silence(2.0), alarm, silence(1.0)])
    m = first_match(x, template)
    assert m is not None and m.score > 0.95
    assert abs(m.index / RATE - 2.0) < 0.01


def test_detects_quiet_alarm_in_noise(alarm, template):
    x = np.concatenate([silence(1.0), alarm * 10 ** (-20 / 20), silence(1.0)])
    x = x + noise(len(x) / RATE, -30)  # roughly 0 dB SNR against the alarm's average level
    m = first_match(x, template)
    assert m is not None and abs(m.index / RATE - 1.0) < 0.02


def test_detects_inverted_polarity(alarm, template):
    assert first_match(-alarm, template) is not None


def test_negative_silence(template):
    assert first_match(silence(5), template) is None


def test_negative_loud_noise(template):
    assert best_score(noise(5, -6), template) < 0.2


def test_negative_notification_like_tones(template):
    x = np.concatenate([tone(0.2, 880), silence(0.1), tone(0.2, 1320), silence(1.0), tone(1.0, 1046.5)])
    assert best_score(x, template) < 0.4


def test_negative_other_chirp(template):
    t = np.arange(round(1.0 * RATE)) / RATE
    chirp = 0.5 * np.sin(2 * np.pi * (300 * t + 1500 * t * t))
    assert best_score(np.concatenate([chirp, silence(1)]).astype(np.float32), template) < 0.4


def test_negative_muted_output(alarm, template):
    # A path that is "playing" but effectively muted must not count as audible.
    assert first_match(alarm * 10 ** (-80 / 20), template) is None


def test_timeline_fills_gaps_and_maps_time(alarm):
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    tl.add(t0, alarm[:480])  # 30 ms
    tl.add(t0 + 30_000, alarm[480:960])  # contiguous
    tl.add(t0 + 1_030_000, alarm[960:1440])  # after a 970 ms gap with no packets
    assert tl.length == 480 * 2 + round(0.97 * RATE) + 480
    assert tl.time_of(0) == pytest.approx(1_700_000_000.0)
    assert tl.index_of(1_700_000_001.03) == 480 * 2 + round(0.97 * RATE)
    i0, x = tl.window(1_700_000_000.5, 1_700_000_000.9)
    assert np.all(x == 0)


def test_timeline_ignores_small_jitter(alarm):
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    tl.add(t0, alarm[:480])
    tl.add(t0 + 40_000, alarm[480:960])  # 10 ms late: jitter, not silence
    assert tl.length == 960


def test_timeline_keeps_bursty_audio_contiguous(alarm, template):
    """Packets of a continuous sound, stamped late after a stall and then early in a burst,
    must stay contiguous: zero-filling the stall would cut a hole into the alarm."""
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    x = alarm[: 2 * round(PERIOD_SECONDS * RATE)]
    packet = 480  # 30 ms
    stamps = []
    t = t0
    for i in range(0, len(x), packet):
        n = i // packet
        jitter = 200_000 if n % 20 == 10 else (-60_000 if n % 20 in (11, 12, 13) else 0)
        stamps.append(t + jitter)
        t += 30_000
    for i, stamp in zip(range(0, len(x), packet), stamps):
        tl.add(stamp, x[i : i + packet])
    assert tl.length == len(x)
    assert tl.stats["gaps_filled"] == 0 and tl.stats["jitter_late_max_s"] >= 0.19
    assert first_match(tl.samples(), template) is not None


def test_timeline_times_come_from_packet_stamps(alarm):
    """On CI the stream carried fewer samples than wall time, and durations measured by counting
    samples came out 30% short. Times must follow the packets' own timestamps."""
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    for n in range(250):  # 30 ms of audio every 40 ms of wall time, for 10 s
        tl.add(t0 + n * 40_000, alarm[(n * 480) % (len(alarm) - 480) :][:480])
    assert tl.length == 250 * 480  # contiguous: 7.5 s of samples
    assert tl.end_time() == pytest.approx(1_700_000_000.0 + 249 * 0.04 + 0.03, abs=1e-6)
    i = tl.index_of(1_700_000_005.0)
    assert abs(tl.time_of(i) - 1_700_000_005.0) <= 0.03
    assert tl.stats["gaps_filled"] == 0 and tl.stats["unfilled_s"] == pytest.approx(2.49, abs=0.01)


def test_last_loud_time(alarm):
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    x = np.concatenate([alarm[: RATE * 2], silence(1.0)])
    tl.add(t0, x)
    end = last_loud_time(tl, 1_700_000_000.0)
    # The alarm's own pattern ends a segment at 1.1 s into a period; 2 s of audio ends inside a gap.
    assert 1_700_000_001.5 <= end <= 1_700_000_002.05
