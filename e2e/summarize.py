#!/usr/bin/env python3
"""Markdown summary of an E2E run (for $GITHUB_STEP_SUMMARY). Usage: summarize.py ARTIFACTS_DIR"""

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def fmt(v, unit="s"):
    return f"{v:.2f}{unit}" if isinstance(v, (int, float)) else "–"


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
    print("| Test | Result | Onset latency | Stop after Dismiss | Match score | Delivered priority |")
    print("|---|---|---|---|---|---|")
    for name in sorted(set(outcomes) | set(metrics)):
        m = metrics.get(name, {})
        print(
            f"| `{name}` | {outcomes.get(name, '?')} | {fmt(m.get('onset_latency'))} | {fmt(m.get('stop_latency'))} "
            f"| {fmt(m.get('onset_score'), '')} | {m.get('delivered_priority') or '–'} |"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
