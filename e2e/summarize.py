#!/usr/bin/env python3
"""Markdown summary of an E2E run (for $GITHUB_STEP_SUMMARY). Usage: summarize.py ARTIFACTS_DIR"""

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def fmt(v, unit="s"):
    return f"{v:.2f}{unit}" if isinstance(v, (int, float)) else "–"


def android(facts) -> str:
    if not isinstance(facts, dict):
        return "–"
    players = ", ".join(facts.get("players") or []) or "nothing playing"
    return f"{players}; alarm volume {facts.get('alarm_volume', '?')}"


def main(artifacts: Path) -> None:
    outcomes = {}
    junit = artifacts / "junit.xml"
    if junit.exists():
        for case in ET.parse(junit).getroot().iter("testcase"):
            name = case.get("name")
            if case.find("failure") is not None:
                outcomes[name] = "❌ failed"
            elif case.find("error") is not None:
                outcomes[name] = "⚠️ error (infrastructure)"
            elif case.find("skipped") is not None:
                outcomes[name] = "⏭️ skipped"
            else:
                outcomes[name] = "✅ passed"
    metrics = {}
    path = artifacts / "metrics.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            metrics[row["test"]] = row
    print("## Balarm E2E\n")
    versions = artifacts / "sdk-versions.txt"
    if versions.exists():
        print("```\n" + versions.read_text().strip() + "\n```\n")
    network = artifacts / "network.txt"
    if network.exists():
        route = network.read_text().splitlines()[0].removeprefix("route: ")
        print(f"Phone → test backend: {route}\n")
    print("Android: the OS's own record of Balarm's audio while ringing. Waveform: how cleanly the")
    print("emulator's audio came through (diagnostic only; stutter lowers it).\n")
    print("| Test | Result | Android | Onset | Heard after | Stop after Dismiss | Rang for | Waveform | Delivered priority |")
    print("|---|---|---|---|---|---|---|---|---|")
    for name in sorted(set(outcomes) | set(metrics)):
        m = metrics.get(name, {})
        print(
            f"| `{name}` | {outcomes.get(name, '?')} | {android(m.get('android'))} | {fmt(m.get('onset_latency'))} "
            f"| {fmt(m.get('heard_latency'))} | {fmt(m.get('stop_latency'))} | {fmt(m.get('rang_for'))} "
            f"| {fmt(m.get('pattern_score'), '')} | {m.get('delivered_priority') or '–'} |"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
