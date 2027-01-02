"""Pytest plugin: machine-readable per-test outcomes for the security suite gate.

Registered with ``-p pytest_security_suite_report`` (``apps/api/scripts`` on
PYTHONPATH) and pointed at an output path with ``C2PRO_SECURITY_SUITE_REPORT``.

Why a plugin instead of the JUnit XML: the gate has to name a test exactly the
way ``pytest`` does (``tests/security/test_x.py::TestY::test_z``) so a recorded
exception in the baseline matches the same test run after run. JUnit's
``classname`` flattens the path into a dotted string, which cannot be turned
back into a node id unambiguously.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_REPORT_ENV = "C2PRO_SECURITY_SUITE_REPORT"

# A failure anywhere beats a skip; a skip beats a pass. setup+teardown reports
# are folded into the same entry so a fixture that fails still names one test.
_RANK = {"passed": 0, "skipped": 1, "failed": 2}

_outcomes: dict[str, dict[str, Any]] = {}


def _skip_reason(report: Any) -> str:
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2])
    return str(longrepr) if longrepr is not None else ""


def pytest_runtest_logreport(report: Any) -> None:
    if not os.environ.get(_REPORT_ENV):
        return
    if report.when not in ("setup", "call"):
        return
    outcome = report.outcome
    if outcome == "passed" and report.when == "setup":
        # A test that got past setup has not passed yet; keep the entry open.
        outcome = "passed"
    entry = _outcomes.get(report.nodeid)
    if entry is not None and _RANK[outcome] <= _RANK[entry["outcome"]]:
        return
    _outcomes[report.nodeid] = {
        "test": report.nodeid,
        "outcome": outcome,
        "phase": report.when,
        "reason": _skip_reason(report) if outcome != "passed" else "",
    }


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    path = os.environ.get(_REPORT_ENV)
    if not path:
        return
    tests = [_outcomes[nodeid] for nodeid in sorted(_outcomes)]
    payload = {
        "schema": 1,
        # Provenance for the gate's evidence: which tree ran, and what pytest
        # itself returned before the gate adjudicated it.
        "rootdir": str(getattr(session.config, "rootpath", "")),
        "pytest_exitstatus": exitstatus,
        "tests": tests,
    }
    Path(path).write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
