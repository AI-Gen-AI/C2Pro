"""A DSN-gated test must not pass in silence when the database must exist.

60 test files across the backend gate themselves on a DSN environment variable
(``pytest.mark.skipif(not DSN, reason="set P0_SEC_ADMIN_DSN ...")`` and
friends). That is the right thing locally, where nobody has a database, and
the wrong thing in CI: the job provisions PostgreSQL, the variable is missing
or mistyped, every test in the file reports SKIPPED and the lane stays green
without having proved anything. Several CI steps work around it with their own
JUnit "no skips" post-checks; this module makes the rule apply to the skip
itself, for every DSN-gated file, without touching any of them.

Context switch, read from the environment of the pytest process:

``C2PRO_REQUIRE_DB=1``      every DSN-gated skip fails.
``C2PRO_REQUIRE_DB=report`` every DSN-gated skip is listed in the job's check
                            summary and the run stays green -- for a job where
                            the database exists but not every DSN is provided
                            yet, so the gap is visible instead of silent.
``C2PRO_REQUIRE_<VAR>=1``   that one variable is required (the convention some
                            test files already implement inline; now honoured
                            centrally, so a file that forgets the check still
                            cannot skip silently).
unset / ``0``               current behaviour: the test skips, as it always did.

``C2PRO_DSN_SKIP_ALLOW=A,B`` exempts the named variables from this guard (a
DSN that is genuinely optional in this context). Every exemption is visible in
the code review of the workflow that sets it.

Only skips whose reason names a ``*_DSN`` variable are affected. A skip for
any other reason -- Docker unavailable, a missing optional package, a real
model not installed -- is left exactly as it was. ``C2PRO_REQUIRE_X_DSN=1`` is
a flag that asks for a DSN, not a DSN, so naming it in a reason does not make
the skip look database-gated.

The reason naming its variable is what makes a skip visible here at all, so it
is not left to discipline: ``tests/unit/scripts/test_dsn_skip_reasons.py``
reads every skip in the tree and fails when a condition depends on a ``*_DSN``
variable that its reason does not name.
"""

from __future__ import annotations

import os
import re
from typing import Any

import pytest

REQUIRE_DB_ENV = "C2PRO_REQUIRE_DB"
ALLOW_ENV = "C2PRO_DSN_SKIP_ALLOW"
SUMMARY_ENV = "GITHUB_STEP_SUMMARY"

# A DSN environment variable named in a skip reason: P0_SEC_ADMIN_DSN,
# C2PRO_MIGRATION_SCRATCH_DSN, ... Deliberately not "any DSN": SENTRY_DSN is an
# SDK configuration value, not a database, and no skip in this repo gates on it.
# ``C2PRO_REQUIRE_X_DSN=1`` asks for a DSN; it is not one, so a reason naming it
# must not be read as a database dependency.
_DSN_VARIABLE = re.compile(r"\b((?!C2PRO_REQUIRE_)[A-Z][A-Z0-9_]*_DSN)\b")

_TRUE = {"1", "true", "yes", "on"}
_REPORT = "report"


def _mode() -> str:
    return os.environ.get(REQUIRE_DB_ENV, "").strip().lower()


def _allowlist() -> frozenset[str]:
    raw = os.environ.get(ALLOW_ENV, "")
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def dsn_variables(reason: str) -> tuple[str, ...]:
    """The DSN variables a skip reason names, in the order they appear."""
    seen: list[str] = []
    for match in _DSN_VARIABLE.finditer(reason or ""):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return tuple(seen)


def decision(reason: str) -> str:
    """``"off"``, ``"report"`` or ``"enforce"`` for one skip reason."""
    variables = dsn_variables(reason)
    if not variables:
        return "off"
    allowed = _allowlist()
    if all(name in allowed for name in variables):
        return "off"
    if any(
        os.environ.get(f"C2PRO_REQUIRE_{name}", "").strip().lower() in _TRUE for name in variables
    ):
        return "enforce"
    mode = _mode()
    if mode in _TRUE:
        return "enforce"
    if mode == _REPORT:
        return "report"
    return "off"


def _reason_of(report: Any) -> str:
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2])
    return str(longrepr) if longrepr is not None else ""


_SUMMARY_HEADER_WRITTEN = False


def _write_summary(lines: list[str]) -> None:
    global _SUMMARY_HEADER_WRITTEN
    path = os.environ.get(SUMMARY_ENV)
    if not path:
        return
    if not _SUMMARY_HEADER_WRITTEN:
        lines = ["## DSN-gated skips (reported, not enforced)", ""] + lines
        _SUMMARY_HEADER_WRITTEN = True
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    report = yield
    if not getattr(report, "skipped", False):
        return report

    reason = _reason_of(report)
    action = decision(reason)
    if action == "off":
        return report

    variables = ", ".join(dsn_variables(reason))
    message = (
        f"{REQUIRE_DB_ENV} says the database must exist here, but this test was "
        f"skipped for want of a DSN ({variables or 'unnamed'}). Set the DSN, or "
        f"exempt the variable in {ALLOW_ENV} with the reason written down."
    )
    if action == "report":
        _write_summary(
            [f"- DSN skip (not yet enforced): `{item.nodeid}` -- {reason.splitlines()[0]}"]
        )
        return report

    report.outcome = "failed"
    report.longrepr = message
    if hasattr(report, "wasxfail"):
        del report.wasxfail
    return report
