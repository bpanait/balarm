"""Print the capture WAVs of failed E2E tests into the job log (gzip + base64).

Artifacts are not always downloadable by whoever reads a run; the log always is. Decode with:
    sed -n '/^BALARM_WAV_BEGIN <name>$/,/^BALARM_WAV_END$/p' log | sed '1d;$d' | base64 -d | gunzip > name.wav
"""

from __future__ import annotations

import base64
import gzip
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_BYTES = 2_000_000  # per file, before compression


def failed_tests(junit: Path) -> list[str]:
    if not junit.exists():
        return []
    names = []
    for case in ET.parse(junit).getroot().iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            names.append(case.get("name", ""))
    return names


def main(artifacts: Path) -> None:
    wavs = []
    for name in failed_tests(artifacts / "junit.xml"):
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        wavs.append(artifacts / f"{safe}.wav")
    wavs.append(artifacts / "capture-baseline-failure.wav")
    for wav in wavs:
        if not wav.exists():
            continue
        data = wav.read_bytes()[:MAX_BYTES]
        encoded = base64.encodebytes(gzip.compress(data, 9)).decode()
        print(f"BALARM_WAV_BEGIN {wav.name}")
        print(encoded, end="")
        print("BALARM_WAV_END")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
