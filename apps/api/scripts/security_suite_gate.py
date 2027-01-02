#!/usr/bin/env python3
"""Gate the whole ``apps/api/tests/security`` directory in the PR pipeline.

Until 2027-01 the PR pipeline ran a hand-picked list of security files: 28 of
the 40 files in that directory were executed by no PR workflow at all, so a
security regression in one of them could only be found by whoever remembered
to run it. This gate runs the directory and makes the result impossible to
miss:

* every failure, error and skip is printed into the job's check summary --
  nothing is hidden behind ``continue-on-error``;
* a failure that is NOT recorded in
  ``apps/api/tests/security/security_suite_baseline.json`` fails the job, so a
  new security regression blocks its own PR;
* a recorded entry that no longer fails is reported as stale, so the baseline
  cannot quietly outlive the defect it documents.

The baseline is a ratchet, not a mute button: it exists only for failures that
already reproduce on ``integration/journey-v1`` when this gate was introduced,
each one with its reason written down next to it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SUMMARY_ENV = "GITHUB_STEP_SUMMARY"


def _input_path(raw: str, what: str) -> Path:
    """Resolve a command-line path, refusing anything outside the working directory.

    Both files this gate reads are named by the CI step that runs it. They are
    validated rather than trusted: a relative path with no ``..`` segment that
    resolves inside the current working directory. The gate never needs to read
    outside it, so a path that tries to is a bug or an injection, not a use case.
    """
    candidate = Path(raw)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise SystemExit(
            f"security_suite_gate: {what} must be a relative path inside the working "
            f"directory, got {raw!r}"
        )
    base = Path.cwd().resolve()
    resolved = (base / candidate).resolve()
    if resolved != base and base not in resolved.parents:
        raise SystemExit(f"security_suite_gate: {what} escapes the working directory: {raw!r}")
    return resolved


def _load_json(path: Path, what: str) -> Any:
    if not path.is_file():
        raise SystemExit(f"security_suite_gate: {what} not found at {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _baseline_tests(baseline: Any) -> dict[str, dict[str, Any]]:
    entries = baseline.get("entries", [])
    recorded: dict[str, dict[str, Any]] = {}
    for entry in entries:
        test = entry.get("test")
        if not test:
            raise SystemExit("security_suite_gate: baseline entry without 'test'")
        recorded[test] = entry
    return recorded


def _table(rows: list[tuple[str, ...]], header: tuple[str, ...]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines.extend("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |" for row in rows)
    return lines


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path("tests/security/security_suite_baseline.json"),
    )
    parser.add_argument(
        "--pytest-exit-code",
        type=int,
        default=None,
        help=(
            "pytest's own exit code. 0 and 1 are adjudicated by this gate (1 means "
            "'some test failed', and the baseline decides whether that is acceptable); "
            "anything else is pytest itself failing -- interrupted, internal error, "
            "usage error, nothing collected -- and fails the job here, so a run that "
            "never executed cannot pass as if it had."
        ),
    )
    args = parser.parse_args()

    report = _load_json(_input_path(str(args.report), "report"), "pytest report")
    baseline = _load_json(_input_path(str(args.baseline), "baseline"), "baseline")
    recorded = _baseline_tests(baseline)

    tests = report.get("tests", [])
    failed = [t for t in tests if t.get("outcome") == "failed"]
    skipped = [t for t in tests if t.get("outcome") == "skipped"]
    passed = [t for t in tests if t.get("outcome") == "passed"]

    new_failures = [t for t in failed if t["test"] not in recorded]
    recorded_failures = [t for t in failed if t["test"] in recorded]
    stale = sorted(set(recorded) - {t["test"] for t in failed})

    lines: list[str] = [
        "## Security suite (whole `apps/api/tests/security` directory)",
        "",
        f"- pytest exit code: {args.pytest_exit_code}",
        (
            f"- Tests: {len(tests)} (passed {len(passed)}, failed {len(failed)}, "
            f"skipped {len(skipped)})"
        ),
        f"- Recorded in the baseline: {len(recorded_failures)}",
        f"- **New failures (blocking): {len(new_failures)}**",
        f"- Stale baseline entries: {len(stale)}",
        "",
    ]

    if failed:
        rows = [
            (t["test"], t.get("phase", ""), (t.get("reason") or "").splitlines()[0][:200])
            for t in failed
        ]
        lines.append("### Failures")
        lines.extend(_table(rows, ("Test", "Phase", "Reason")))
        lines.append("")

    if skipped:
        by_reason = Counter(
            (t.get("reason") or "sin motivo").splitlines()[0][:160] for t in skipped
        )
        lines.append("### Skips")
        lines.extend(_table([(r, str(n)) for r, n in by_reason.most_common()], ("Reason", "Tests")))
        lines.append("")

    if stale:
        lines.append("### Stale baseline entries (no longer failing -- remove them)")
        lines.extend(_table([(test,) for test in stale], ("Test",)))
        lines.append("")

    text = "\n".join(lines)
    print(text)
    summary_path = os.environ.get(SUMMARY_ENV)
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")

    if args.pytest_exit_code is not None and args.pytest_exit_code not in (0, 1):
        message = (
            f"pytest exited with {args.pytest_exit_code}: the run itself failed "
            "(interrupted, internal error, usage error or nothing collected), so "
            "this result cannot be trusted even if the report looks clean"
        )
        print(message, file=sys.stderr)
        print(f"::error title=Security suite::{message}")
        return 1
    if not tests:
        print("security_suite_gate: the report contains no tests", file=sys.stderr)
        return 1
    if new_failures:
        for test in new_failures:
            print(f"::error title=Security suite::unrecorded failure in {test['test']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
