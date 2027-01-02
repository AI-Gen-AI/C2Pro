#!/usr/bin/env python3
"""Re-record ``tests/security/security_suite_baseline.json`` from a real run.

The gate (``security_suite_gate.py``) matches a failure by node id *and* by the
signature of its failure line, so the baseline has to be built from an actual
report rather than typed by hand. This script is that step:

    python -m pytest tests/security -p pytest_security_suite_report ...
    python scripts/record_security_suite_baseline.py \
        --report security-suite-report.json --source "PR #1625"

What it keeps and what it refuses:

* the written ``reason`` of every entry already in the baseline, and its
  ``recorded`` date, so re-recording never loses why a failure is tolerated;
* a failure the old baseline did not have is only added with ``--accept-new``,
  because adding one is the decision the gate exists to force someone to make
  out loud;
* skips are rewritten from the report (node id plus reason) -- they are a
  description of what does not run, not a permission slip;
* an entry whose test no longer fails is dropped, and the script says so.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA = 2


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument(
        "--baseline", type=Path, default=Path("tests/security/security_suite_baseline.json")
    )
    parser.add_argument("--source", default="", help="Where this record came from (PR, job, SHA).")
    parser.add_argument(
        "--accept-new",
        action="store_true",
        help="Also record failures the previous baseline did not have.",
    )
    parser.add_argument("--note", default=None, help="Replace the baseline note.")
    args = parser.parse_args()

    report = _load(args.report)
    previous = _load(args.baseline)
    previous_entries = {entry["test"]: entry for entry in previous.get("entries", [])}

    failures = [t for t in report.get("tests", []) if t.get("outcome") == "failed"]
    skipped = [t for t in report.get("tests", []) if t.get("outcome") == "skipped"]

    unknown = sorted(t["test"] for t in failures if t["test"] not in previous_entries)
    if unknown and not args.accept_new:
        for test in unknown:
            print(f"refusing to record a new failure without --accept-new: {test}")
        return 1

    today = date.today().isoformat()
    entries: list[dict[str, Any]] = []
    for test in sorted(failures, key=lambda t: t["test"]):
        old = previous_entries.get(test["test"], {})
        entries.append(
            {
                "test": test["test"],
                "phase": test.get("phase", ""),
                "signature": test.get("signature", ""),
                "detail": test.get("detail", ""),
                "reason": old.get("reason", "PENDIENTE: explica por que este fallo ya existia."),
                "recorded": old.get("recorded", today),
                "source": old.get("source", args.source),
            }
        )

    skips = [
        {
            "test": test["test"],
            "phase": test.get("phase", ""),
            "detail": test.get("detail", ""),
        }
        for test in sorted(skipped, key=lambda t: t["test"])
    ]

    dropped = sorted(set(previous_entries) - {test["test"] for test in failures})
    payload = {
        "schema": SCHEMA,
        "note": args.note if args.note is not None else previous.get("note", ""),
        "entries": entries,
        "skips": skips,
    }
    args.baseline.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print(f"recorded {len(entries)} failures and {len(skips)} skips in {args.baseline}")
    for test in dropped:
        print(f"dropped (no longer failing): {test}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
