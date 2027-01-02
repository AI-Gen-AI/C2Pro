"""Pytest plugin: machine-readable per-test outcomes for the security suite gate.

Registered with ``-p pytest_security_suite_report`` (``apps/api/scripts`` on
PYTHONPATH) and pointed at an output path with ``C2PRO_SECURITY_SUITE_REPORT``.

Why a plugin instead of the JUnit XML: the gate has to name a test exactly the
way ``pytest`` does (``tests/security/test_x.py::TestY::test_z``) so a recorded
exception in the baseline matches the same test run after run. JUnit's
``classname`` flattens the path into a dotted string, which cannot be turned
back into a node id unambiguously.

Every phase counts, teardown included: a test whose body passes and whose
fixture fails on the way out is a failure, and pytest's exit code says so, so a
report that folded only setup and call would disagree with the run it describes.

Each failure and skip also carries a *signature*: the phase plus the normalised
exception line, hashed. The node id alone cannot tell "the failure we recorded
is still the same failure" from "this node id now fails for a different
reason", and the second one is new information the gate must not swallow.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

_REPORT_ENV = "C2PRO_SECURITY_SUITE_REPORT"

# A failure anywhere beats a skip; a skip beats a pass. Every phase is folded
# into one entry, so a fixture that fails still names one test.
_RANK = {"passed": 0, "skipped": 1, "failed": 2}

# Text that changes between runs without meaning anything: identifiers the test
# generated itself, temporary paths, object addresses. Numbers are deliberately
# NOT normalised: a status code, a row count or a version changing is exactly
# the kind of difference the signature exists to catch.
_UNSTABLE = (
    (
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
        "<uuid>",
    ),
    (re.compile(r"0x[0-9a-f]+", re.I), "<addr>"),
    (re.compile(r"/tmp/\S+"), "<tmp>"),
    (re.compile(r"/builds/\S+"), "<path>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<hex>"),
    (re.compile(r"\s+"), " "),
)

_outcomes: dict[str, dict[str, Any]] = {}


def _failure_text(report: Any) -> str:
    """The one line that names the failure: ``AssertionError: assert 401 == 200``."""
    longrepr = getattr(report, "longrepr", None)
    crash = getattr(longrepr, "reprcrash", None)
    message = getattr(crash, "message", None)
    if message:
        return str(message)
    return str(longrepr) if longrepr is not None else ""


def _skip_text(report: Any) -> str:
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2])
    return str(longrepr) if longrepr is not None else ""


def _normalise(text: str) -> str:
    for pattern, replacement in _UNSTABLE:
        text = pattern.sub(replacement, text)
    return text.strip()[:400]


def _signature(phase: str, text: str) -> str:
    payload = f"{phase}|{_normalise(text)}".encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def pytest_runtest_logreport(report: Any) -> None:
    if not os.environ.get(_REPORT_ENV):
        return
    outcome = report.outcome
    entry = _outcomes.get(report.nodeid)
    if entry is not None:
        if _RANK[outcome] < _RANK[entry["outcome"]]:
            # A later phase cannot downgrade what already happened.
            return
        if _RANK[outcome] == _RANK[entry["outcome"]] and not (
            outcome == "passed" and entry["phase"] == "setup"
        ):
            # Same severity: the first record already describes the test. The
            # one exception is a pass moving from setup to call, so the entry
            # says the body ran instead of stopping at "setup was fine".
            return
    detail = ""
    signature = ""
    if outcome == "failed":
        detail = _failure_text(report)
        signature = _signature(report.when, detail)
    elif outcome == "skipped":
        detail = _skip_text(report)
        signature = _signature(report.when, detail)
    _outcomes[report.nodeid] = {
        "test": report.nodeid,
        "outcome": outcome,
        "phase": report.when,
        "signature": signature,
        "detail": _normalise(detail) if detail else "",
    }


def _report_path() -> Path | None:
    """Where to write the report, validated the way the gate validates its inputs.

    The path comes from the environment of the CI step that runs pytest, so it
    is checked rather than trusted: relative, with no ``..`` segment, and inside
    the working directory. The plugin never needs to write outside it.
    """
    raw = os.environ.get(_REPORT_ENV)
    if not raw:
        return None
    candidate = Path(raw)
    base = Path.cwd().resolve()
    resolved = (base / candidate).resolve()
    if candidate.is_absolute() or ".." in candidate.parts or base not in resolved.parents:
        raise SystemExit(
            f"pytest_security_suite_report: {_REPORT_ENV} must be a relative path inside "
            f"the working directory, got {raw!r}"
        )
    return resolved


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    path = _report_path()
    if path is None:
        return
    tests = [_outcomes[nodeid] for nodeid in sorted(_outcomes)]
    payload = {
        "schema": 2,
        # Provenance for the gate's evidence: which tree ran, and what pytest
        # itself returned before the gate adjudicated it.
        "rootdir": str(getattr(session.config, "rootpath", "")),
        "pytest_exitstatus": exitstatus,
        "tests": tests,
    }
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
