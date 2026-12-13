#!/usr/bin/env python3
"""Generate the bundled alarm sound deterministically.

The pattern is distinctive on purpose: an up-chirp, two tones, a down-chirp, then a
pause, repeated every PERIOD_SECONDS. Chirps give a sharp cross-correlation peak, so
the E2E harness can tell this alarm apart from notification tones or noise.
The same file is the app's alarm asset and the test harness's correlation template.

Usage: python3 tools/make_alarm_wav.py [output.wav]
"""

from __future__ import annotations

import math
import struct
import sys
import wave
from pathlib import Path

RATE = 48_000
PERIOD_SECONDS = 1.5
PERIODS = 3
AMPLITUDE = 0.7  # about -3 dBFS
FADE_SECONDS = 0.004

# (start, end, kind, f0, f1) within one period; gaps are silence.
SEGMENTS = [
    (0.00, 0.30, "chirp", 600.0, 2400.0),
    (0.36, 0.52, "tone", 1046.5, 1046.5),
    (0.58, 0.74, "tone", 1568.0, 1568.0),
    (0.80, 1.10, "chirp", 2400.0, 800.0),
]

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "android/app/src/main/res/raw/balarm_alarm.wav"


def one_period() -> list[float]:
    n = round(PERIOD_SECONDS * RATE)
    out = [0.0] * n
    fade = round(FADE_SECONDS * RATE)
    for start, end, kind, f0, f1 in SEGMENTS:
        i0, i1 = round(start * RATE), round(end * RATE)
        length = i1 - i0
        duration = length / RATE
        for k in range(length):
            t = k / RATE
            if kind == "chirp":
                phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * duration))
            else:
                phase = 2 * math.pi * f0 * t
            env = 1.0
            if k < fade:
                env = 0.5 - 0.5 * math.cos(math.pi * k / fade)
            elif k >= length - fade:
                env = 0.5 - 0.5 * math.cos(math.pi * (length - 1 - k) / fade)
            out[i0 + k] = AMPLITUDE * env * math.sin(phase)
    return out


def write(path: Path) -> None:
    samples = one_period() * PERIODS
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", round(s * 32767)) for s in samples))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    write(target)
    print(f"wrote {target} ({PERIODS} x {PERIOD_SECONDS}s at {RATE} Hz)")
