"""Offline checks of the alarm detector, including the negative controls from the design doc."""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from harness import ALARM_WAV, REPO_ROOT
from harness.signal import (
    DEFAULT_NCC_THRESHOLD,
    PERIOD_SECONDS,
    RATE,
    SEGMENT_SPANS,
    Timeline,
    best_score,
    chain_scores,
    first_match,
    last_loud_time,
    load_template,
    ncc,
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


def underrun(x: np.ndarray, every_s: float, hole_s: tuple[float, float], seed: int = 3) -> np.ndarray:
    """Guest-side underruns: silence is inserted and the sound resumes where it left off,
    so everything after each hole arrives later than it should."""
    r = np.random.default_rng(seed)
    out, i = [], 0
    step = round(every_s * RATE)
    while i < len(x):
        n = int(r.integers(step // 2, step * 3 // 2))
        out.append(x[i : i + n])
        out.append(np.zeros(round(r.uniform(*hole_s) * RATE), dtype=np.float32))
        i += n
    return np.concatenate(out)


def test_segment_spans_match_generator():
    spec = importlib.util.spec_from_file_location("make_alarm_wav", REPO_ROOT / "tools/make_alarm_wav.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert SEGMENT_SPANS == [(start, end) for start, end, *_ in gen.SEGMENTS]


def test_detects_alarm_shifted_by_guest_underruns(alarm, template):
    """CI: with the shade opening, the guest's mixer underran and the pattern drifted inside each
    period. The whole-period correlation fails; the chain of the four sounds still finds it."""
    x = np.concatenate([silence(1.0), underrun(alarm, every_s=0.25, hole_s=(0.02, 0.06)), silence(1.0)])
    assert float(ncc(x, template).max()) < DEFAULT_NCC_THRESHOLD
    m = first_match(x, template)
    assert m is not None and abs(m.index / RATE - 1.0) < 0.06


def test_negative_alarm_sounds_out_of_order(template):
    spans = [template[round(a * RATE) : round(b * RATE)] for a, b in SEGMENT_SPANS]
    reordered = [spans[3], silence(0.06), spans[2], silence(0.06), spans[1], silence(0.06), spans[0], silence(0.4)]
    assert best_score(np.concatenate(reordered * 3), template) < 0.4


def test_chain_needs_all_four_sounds(template):
    """The shift-tolerant score must not widen what counts as the alarm: one sound missing
    and it collapses (the whole-period correlation alone still scores 3-of-4 patterns)."""
    for k, (a, b) in enumerate(SEGMENT_SPANS):
        period = template.copy()
        period[round(a * RATE) : round(b * RATE)] = 0
        assert float(chain_scores(np.tile(period, 3), template).max()) < 0.2, f"sound {k} missing"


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


def test_timeline_ignores_timestamp_rounding(alarm):
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    tl.add(t0, alarm[:480])
    tl.add(t0 + 30_001, alarm[480:960])  # 1 us late: rounding, not missing audio
    assert tl.length == 960


def test_lost_audio_stays_aligned_and_matches(alarm, template):
    """CI showed ~25% of a playing alarm lost in short holes, later packets never catching up.
    Zero-filled holes keep the pattern aligned, so it still matches and times stay true."""
    rng = np.random.default_rng(7)
    x = alarm[: 2 * round(PERIOD_SECONDS * RATE)]
    kept = [i for i in range(0, len(x), 480) if rng.random() >= 0.25]
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    for i in kept:
        tl.add(t0 + i * 1_000_000 // RATE, x[i : i + 480])
    assert tl.stats["gaps_filled"] > 5 and tl.stats["ahead_max_s"] == 0
    match = first_match(tl.samples(), template)
    assert match is not None and match.score > 0.6
    # Joining the same packets end to end shifts everything after each hole: what failed on CI.
    joined = np.concatenate([x[i : i + 480] for i in kept])
    assert best_score(joined, template) < match.score - 0.2


def test_timeline_times_come_from_packet_stamps(alarm):
    """Durations must follow the packets' own timestamps, never a count of delivered samples."""
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    for n in range(250):  # 30 ms of audio every 40 ms of wall time, for 10 s
        tl.add(t0 + n * 40_000, alarm[(n * 480) % (len(alarm) - 480) :][:480])
    assert tl.end_time() == pytest.approx(1_700_000_000.0 + 249 * 0.04 + 0.03, abs=1e-6)
    assert tl.length == round((249 * 0.04 + 0.03) * RATE)  # holes are zero-filled
    i = tl.index_of(1_700_000_005.0)
    assert abs(tl.time_of(i) - 1_700_000_005.0) <= 1 / RATE
    assert tl.stats["gaps_filled"] == 249 and tl.stats["gap_max_s"] == pytest.approx(0.01, abs=1e-6)


def test_last_loud_time(alarm):
    tl = Timeline(RATE)
    t0 = 1_700_000_000_000_000
    x = np.concatenate([alarm[: RATE * 2], silence(1.0)])
    tl.add(t0, x)
    end = last_loud_time(tl, 1_700_000_000.0)
    # The alarm's own pattern ends a segment at 1.1 s into a period; 2 s of audio ends inside a gap.
    assert 1_700_000_001.5 <= end <= 1_700_000_002.05
