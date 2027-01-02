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
* a recorded entry documents one specific failure, not "this test may be
  broken": if the same node id fails in a different phase or with a different
  exception line, the job fails too, because that is a failure nobody has
  looked at yet;
* a skip that is not recorded fails the job, and so does a recorded skip whose
  reason changed -- a test that quietly stops running is a test that is no
  longer guarding anything;
* a recorded entry or skip that no longer happens is reported as stale, so the
  baseline cannot quietly outlive the defect it documents;
* pytest's own exit code is part of the adjudication: 2 or above (interrupted,
  internal error, usage error, nothing collected) fails the job, and so does an
  exit code of 1 with no failure in the report, since the two disagree about
  what happened.

The baseline is a ratchet, not a mute button: it exists only for failures that
already reproduce on ``integration/journey-v1`` when this gate was introduced,
each one with its reason written down next to it. Re-record it with
``scripts/record_security_suite_baseline.py``, which keeps the written reasons
and refuses to add an unrecorded failure without ``--accept-new``.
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
SCHEMA = 2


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


def _index(entries: list[dict[str, Any]], what: str) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for entry in entries:
        test = entry.get("test")
        if not test:
            raise SystemExit(f"security_suite_gate: baseline {what} entry without 'test'")
        indexed[test] = entry
    return indexed


def _baseline(baseline: Any) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    schema = baseline.get("schema")
    if schema != SCHEMA:
        raise SystemExit(
            f"security_suite_gate: baseline schema {schema!r} is not {SCHEMA}; re-record it "
            "with scripts/record_security_suite_baseline.py so every entry carries its phase "
            "and signature"
        )
    return (
        _index(baseline.get("entries", []), "failure"),
        _index(baseline.get("skips", []), "skip"),
    )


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
            "'some test failed', and the baseline decides whether that failure is the "
            "one already recorded); anything else is pytest itself failing -- "
            "interrupted, internal error, usage error, nothing collected -- and fails "
            "the job here, so a run that never executed cannot pass as if it had."
        ),
    )
    args = parser.parse_args()

    report = _load_json(_input_path(str(args.report), "report"), "pytest report")
    baseline = _load_json(_input_path(str(args.baseline), "baseline"), "baseline")
    recorded_failures, recorded_skips = _baseline(baseline)

    tests = report.get("tests", [])
    failed = [t for t in tests if t.get("outcome") == "failed"]
    skipped = [t for t in tests if t.get("outcome") == "skipped"]
    passed = [t for t in tests if t.get("outcome") == "passed"]

    new_failures = [t for t in failed if t["test"] not in recorded_failures]
    changed_failures = [
        (t, recorded_failures[t["test"]])
        for t in failed
        if t["test"] in recorded_failures
        and (
            t.get("signature") != recorded_failures[t["test"]].get("signature")
            or t.get("phase") != recorded_failures[t["test"]].get("phase")
        )
    ]
    changed_ids = {test["test"] for test, _ in changed_failures}
    known_failures = [
        t for t in failed if t["test"] in recorded_failures and t["test"] not in changed_ids
    ]
    stale_failures = sorted(set(recorded_failures) - {t["test"] for t in failed})

    new_skips = [t for t in skipped if t["test"] not in recorded_skips]
    changed_skips = [
        (t, recorded_skips[t["test"]])
        for t in skipped
        if t["test"] in recorded_skips
        and (t.get("detail") or "") != (recorded_skips[t["test"]].get("detail") or "")
    ]
    stale_skips = sorted(set(recorded_skips) - {t["test"] for t in skipped})

    blocking = bool(new_failures or changed_failures or new_skips or changed_skips)

    lines: list[str] = [
        "## Security suite (whole `apps/api/tests/security` directory)",
        "",
        f"- pytest exit code: {args.pytest_exit_code}",
        (
            f"- Tests: {len(tests)} (passed {len(passed)}, failed {len(failed)}, "
            f"skipped {len(skipped)})"
        ),
        f"- Recorded failures still failing: {len(known_failures)}",
        f"- Recorded skips still skipping: {len(skipped) - len(new_skips) - len(changed_skips)}",
        f"- **New failures (blocking): {len(new_failures)}**",
        f"- **Changed failures on a recorded test (blocking): {len(changed_failures)}**",
        f"- **New or changed skips (blocking): {len(new_skips) + len(changed_skips)}**",
        f"- Stale baseline entries: {len(stale_failures)} failures, {len(stale_skips)} skips",
        "",
    ]

    if failed:
        rows = [
            (t["test"], t.get("phase", ""), (t.get("detail") or "").splitlines()[0][:200])
            for t in failed
        ]
        lines.append("### Failures")
        lines.extend(_table(rows, ("Test", "Phase", "Reason")))
        lines.append("")

    if changed_failures:
        lines.append("### Changed failures on a recorded test (blocking)")
        lines.append("")
        lines.append("The test still fails, but not the way the baseline documents it.")
        lines.append("")
        lines.extend(
            _table(
                [
                    (
                        test["test"],
                        f"{recorded.get('phase', '')}: {recorded.get('detail', '')}"[:200],
                        f"{test.get('phase', '')}: {test.get('detail', '')}"[:200],
                    )
                    for test, recorded in changed_failures
                ],
                ("Test", "Recorded", "Now"),
            )
        )
        lines.append("")

    if new_skips or changed_skips:
        lines.append("### New or changed skips (blocking)")
        lines.append("")
        lines.extend(
            _table(
                [
                    (t["test"], "new", (t.get("detail") or "sin motivo").splitlines()[0][:160])
                    for t in new_skips
                ]
                + [
                    (
                        t["test"],
                        "reason changed",
                        (t.get("detail") or "sin motivo").splitlines()[0][:160],
                    )
                    for t, _ in changed_skips
                ],
                ("Test", "Change", "Reason"),
            )
        )
        lines.append("")

    if skipped:
        by_reason = Counter(
            (t.get("detail") or "sin motivo").splitlines()[0][:160] for t in skipped
        )
        lines.append("### Skips")
        lines.extend(_table([(r, str(n)) for r, n in by_reason.most_common()], ("Reason", "Tests")))
        lines.append("")

    if stale_failures or stale_skips:
        lines.append("### Stale baseline entries (no longer happening -- remove them)")
        lines.extend(
            _table(
                [(test, "failure") for test in stale_failures]
                + [(test, "skip") for test in stale_skips],
                ("Test", "Kind"),
            )
        )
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
    if args.pytest_exit_code == 1 and not failed:
        message = (
            "pytest exited with 1 but the report records no failure: the report and "
            "the run disagree, so there is no way to tell what failed"
        )
        print(message, file=sys.stderr)
        print(f"::error title=Security suite::{message}")
        return 1
    if args.pytest_exit_code == 0 and failed:
        message = (
            "pytest exited with 0 but the report records failures: the report and the "
            "run disagree, so neither can be trusted"
        )
        print(message, file=sys.stderr)
        print(f"::error title=Security suite::{message}")
        return 1
    if blocking:
        for test in new_failures:
            print(f"::error title=Security suite::unrecorded failure in {test['test']}")
        for test, _ in changed_failures:
            print(
                f"::error title=Security suite::{test['test']} now fails differently "
                "than the baseline records"
            )
        for test in new_skips:
            print(f"::error title=Security suite::{test['test']} skipped and is not recorded")
        for test, _ in changed_skips:
            print(f"::error title=Security suite::{test['test']} skip reason changed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
