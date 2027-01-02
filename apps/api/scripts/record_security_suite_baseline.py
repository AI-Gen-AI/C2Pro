#!/usr/bin/env python3
"""Re-record ``tests/security/security_suite_baseline.json`` from a real run.

The gate (``security_suite_gate.py``) matches a failure by node id *and* by the
signature of its failure line, and matches a skip by its reason, so the
baseline has to be built from an actual report rather than typed by hand. This
script is that step:

    python -m pytest tests/security -p pytest_security_suite_report ...
    python scripts/record_security_suite_baseline.py \
        --report security-suite-report.json --source "PR #1625"

What it keeps and what it refuses:

* the written ``reason`` of every failure already in the baseline, and its
  ``recorded`` date, so re-recording never loses why a failure is tolerated;
* the written ``why`` of every skip already in the baseline, for the same
  reason: a skip nobody explained is a test nobody noticed stopped running;
* a failure or a skip the old baseline did not have is only recorded with
  ``--accept-new``, and a new skip also needs ``--skip-why`` -- adding one is
  the decision the gate exists to force someone to make out loud;
* it refuses to record from a report that is missing or empty: an empty
  baseline built from a run that never happened would exempt everything;
* an entry whose test no longer fails, or no longer skips, is dropped, and the
  script says which.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA = 2
PENDING_REASON = "PENDIENTE: explica por que este fallo ya existia."


def _safe_path(raw: str, what: str) -> Path:
    """Resolve a path the same way the gate does: relative, and inside the cwd.

    The report and the baseline are named by the CI step that runs this, and a
    path that climbs out of the working directory is a bug or an injection, not
    a use case. Validating here keeps the two scripts on one rule.
    """
    candidate = Path(raw)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise SystemExit(
            f"record_security_suite_baseline: {what} must be a relative path inside the "
            f"working directory, got {raw!r}"
        )
    base = Path.cwd().resolve()
    resolved = (base / candidate).resolve()
    if resolved != base and base not in resolved.parents:
        raise SystemExit(
            f"record_security_suite_baseline: {what} escapes the working directory: {raw!r}"
        )
    return resolved


def _read(path: Path, what: str, *, required: bool) -> Any:
    if not path.is_file():
        if required:
            raise SystemExit(
                f"record_security_suite_baseline: {what} not found at {path}; refusing to "
                "record a baseline from a run that left no report"
            )
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _failures(report: Any) -> list[dict[str, Any]]:
    return [t for t in report.get("tests", []) if t.get("outcome") == "failed"]


def _skips(report: Any) -> list[dict[str, Any]]:
    return [t for t in report.get("tests", []) if t.get("outcome") == "skipped"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=str)
    parser.add_argument(
        "--baseline", type=str, default="tests/security/security_suite_baseline.json"
    )
    parser.add_argument("--source", default="", help="Where this record came from (PR, job, SHA).")
    parser.add_argument(
        "--accept-new",
        action="store_true",
        help="Also record failures and skips the previous baseline did not have.",
    )
    parser.add_argument(
        "--skip-why",
        default="",
        help="Why the new skips in this run are acceptable; required when there are new ones.",
    )
    parser.add_argument(
        "--skip-why-file",
        default="",
        help=(
            "JSON object mapping a substring of a skip reason to why that group of skips is "
            "accepted, so each group carries its own written justification."
        ),
    )
    parser.add_argument("--note", default=None, help="Replace the baseline note.")
    args = parser.parse_args()

    report = _read(_safe_path(args.report, "report"), "pytest report", required=True)
    if not report.get("tests"):
        raise SystemExit(
            "record_security_suite_baseline: the report contains no tests; an empty baseline "
            "recorded from an empty run would exempt every future failure"
        )
    baseline_path = _safe_path(args.baseline, "baseline")
    previous = _read(baseline_path, "baseline", required=False)
    previous_failures = {entry["test"]: entry for entry in previous.get("entries", [])}
    previous_skips = {entry["test"]: entry for entry in previous.get("skips", [])}

    failures = _failures(report)
    skips = _skips(report)
    new_failures = sorted(t["test"] for t in failures if t["test"] not in previous_failures)
    new_skips = sorted(t["test"] for t in skips if t["test"] not in previous_skips)

    if new_failures and not args.accept_new:
        for test in new_failures:
            print(f"refusing to record a new failure without --accept-new: {test}")
        return 1
    if new_skips and not args.accept_new:
        for test in new_skips:
            print(f"refusing to record a new skip without --accept-new: {test}")
        return 1
    overrides: dict[str, str] = {}
    if args.skip_why_file:
        raw = _read(_safe_path(args.skip_why_file, "skip reasons"), "skip reasons", required=True)
        if not isinstance(raw, dict):
            raise SystemExit(
                "record_security_suite_baseline: the skip reasons file must be a JSON object "
                "mapping a substring of the skip reason to its justification"
            )
        overrides = {str(key): str(value) for key, value in raw.items()}

    def why_for(test: dict[str, Any]) -> str:
        detail = test.get("detail") or ""
        for needle, why in overrides.items():
            if needle in detail:
                return why
        return args.skip_why.strip()

    unexplained = [
        test for test in skips if not why_for(test) and test["test"] not in previous_skips
    ]
    if unexplained:
        for test in unexplained:
            print(f"refusing to record a new skip without a written why: {test['test']}")
        return 1

    today = date.today().isoformat()
    entries: list[dict[str, Any]] = []
    for test in sorted(failures, key=lambda t: t["test"]):
        old = previous_failures.get(test["test"], {})
        entries.append(
            {
                "test": test["test"],
                "phase": test.get("phase", ""),
                "signature": test.get("signature", ""),
                "detail": test.get("detail", ""),
                "reason": old.get("reason", PENDING_REASON),
                "recorded": old.get("recorded", today),
                "source": old.get("source", args.source),
            }
        )

    skip_entries = [
        {
            "test": test["test"],
            "phase": test.get("phase", ""),
            "detail": test.get("detail", ""),
            "why": previous_skips.get(test["test"], {}).get("why", why_for(test)),
        }
        for test in sorted(skips, key=lambda t: t["test"])
    ]

    dropped = sorted(set(previous_failures) - {test["test"] for test in failures})
    payload = {
        "schema": SCHEMA,
        "note": args.note if args.note is not None else previous.get("note", ""),
        "entries": entries,
        "skips": skip_entries,
    }
    baseline_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print(f"recorded {len(entries)} failures and {len(skip_entries)} skips in {baseline_path}")
    for test in dropped:
        print(f"dropped (no longer failing): {test}")
    for test in sorted(set(previous_skips) - {skip["test"] for skip in skip_entries}):
        print(f"dropped (no longer skipping): {test}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
