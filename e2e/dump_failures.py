"""Print the capture WAVs of failed E2E tests into the job log (gzip + base64).

Usage: python e2e/dump_failures.py ARTIFACTS [--also REGEX]
  --also REGEX   also print the WAVs of tests whose name matches REGEX, passed or not
                 (to study the margins of tests that only just pass).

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


def selected_tests(junit: Path, also: str | None = None) -> list[str]:
    """Failed tests, plus tests matching `also` that ran (were not skipped)."""
    if not junit.exists():
        return []
    names = []
    for case in ET.parse(junit).getroot().iter("testcase"):
        name = case.get("name", "")
        failed = case.find("failure") is not None or case.find("error") is not None
        wanted = also is not None and case.find("skipped") is None and re.search(also, name)
        if failed or wanted:
            names.append(name)
    return names


def main(artifacts: Path, also: str | None = None) -> None:
    wavs = []
    for name in selected_tests(artifacts / "junit.xml", also):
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
    args = sys.argv[1:]
    pattern = None
    if "--also" in args:
        i = args.index("--also")
        pattern = args[i + 1]
        del args[i : i + 2]
    main(Path(args[0]), pattern)
