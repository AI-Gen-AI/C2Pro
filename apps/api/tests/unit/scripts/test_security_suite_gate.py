"""The security suite gate, exercised end to end.

TS-SEC-GATE-001. Every case runs the real plugin under a real pytest process
and then the real gate script, because the defects this file guards against
lived in the seam between them: a teardown failure the plugin dropped, a
failure whose text changed under an already-recorded node id, a skip that
stopped running without anyone noticing. A unit test with a hand-written report
would have agreed with the broken code.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

API_DIR = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = API_DIR / "scripts"
PLUGIN = SCRIPTS_DIR / "pytest_security_suite_report.py"
GATE = SCRIPTS_DIR / "security_suite_gate.py"
RECORDER = SCRIPTS_DIR / "record_security_suite_baseline.py"


def _run_pytest(tmp_path: Path, body: str) -> tuple[dict[str, Any], int]:
    """Run one generated test file under the plugin and return (report, exit code)."""
    (tmp_path / "test_sample.py").write_text(body, encoding="utf-8")
    report_path = tmp_path / "report.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_sample.py",
            "-p",
            "pytest_security_suite_report",
            "-q",
            "--tb=short",
            "-p",
            "no:cacheprovider",
        ],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(SCRIPTS_DIR),
            # Relative, like the workflow sets it: the plugin refuses a path
            # that could point outside the tree it is reporting on.
            "C2PRO_SECURITY_SUITE_REPORT": "report.json",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert report_path.is_file(), result.stdout + result.stderr
    return json.loads(report_path.read_text(encoding="utf-8")), result.returncode


def _run_gate(
    tmp_path: Path, baseline: dict[str, Any], report: dict[str, Any], exit_code: int
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            str(GATE),
            "--report",
            "report.json",
            "--baseline",
            "baseline.json",
            "--pytest-exit-code",
            str(exit_code),
        ],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def _baseline(
    entries: list[dict[str, Any]] | None = None, skips: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"schema": 2, "note": "test", "entries": entries or [], "skips": skips or []}


PASSING = """
def test_passes():
    assert 1 == 1
"""

FAILING = """
def test_fails():
    assert 1 == 2
"""

FAILING_DIFFERENTLY = """
def test_fails():
    assert 1 == 3
"""

TEARDOWN_FAILURE = """
import pytest

@pytest.fixture
def broken():
    yield
    raise RuntimeError("teardown exploded")

def test_body_is_fine(broken):
    assert 1 == 1
"""

NEW_SKIP = """
import pytest

def test_skips():
    pytest.skip("needs a DSN")
"""


def test_plugin_records_a_teardown_failure(tmp_path: Path) -> None:
    """A fixture that fails on the way out is a failure, not a pass."""
    report, exit_code = _run_pytest(tmp_path, TEARDOWN_FAILURE)

    assert exit_code == 1
    (entry,) = report["tests"]
    assert entry["outcome"] == "failed"
    assert entry["phase"] == "teardown"
    assert "teardown exploded" in entry["detail"]


def test_teardown_failure_with_empty_baseline_blocks(tmp_path: Path) -> None:
    """TS-SEC-GATE-001: the case the old gate waved through."""
    report, exit_code = _run_pytest(tmp_path, TEARDOWN_FAILURE)

    gate = _run_gate(tmp_path, _baseline(), report, exit_code)

    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "New failures (blocking): 1" in gate.stdout
    assert "test_body_is_fine" in gate.stdout


def test_recorded_failure_with_the_same_signature_passes(tmp_path: Path) -> None:
    """Positive control: a recorded failure, unchanged, does not block."""
    report, exit_code = _run_pytest(tmp_path, FAILING)
    (entry,) = report["tests"]
    baseline = _baseline([{**entry, "reason": "defecto conocido"}])

    gate = _run_gate(tmp_path, baseline, report, exit_code)

    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "New failures (blocking): 0" in gate.stdout


def test_changed_failure_on_a_recorded_node_id_blocks(tmp_path: Path) -> None:
    """TS-SEC-GATE-001: the node id matches, the failure does not."""
    first, first_exit = _run_pytest(tmp_path, FAILING)
    (entry,) = first["tests"]
    baseline = _baseline([{**entry, "reason": "defecto conocido"}])

    second, second_exit = _run_pytest(tmp_path, FAILING_DIFFERENTLY)
    gate = _run_gate(tmp_path, baseline, second, second_exit)

    assert first_exit == second_exit == 1
    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "Changed failures on a recorded test (blocking): 1" in gate.stdout
    assert "assert 1 == 2" in gate.stdout
    assert "assert 1 == 3" in gate.stdout


def test_unrecorded_skip_blocks(tmp_path: Path) -> None:
    """A test that stops running is a test that stops guarding."""
    report, exit_code = _run_pytest(tmp_path, NEW_SKIP)

    gate = _run_gate(tmp_path, _baseline(), report, exit_code)

    assert exit_code == 0
    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "New or changed skips (blocking): 1" in gate.stdout


def test_recorded_skip_passes_and_a_changed_reason_blocks(tmp_path: Path) -> None:
    """Positive and negative control on the same mechanism."""
    report, exit_code = _run_pytest(tmp_path, NEW_SKIP)
    (entry,) = report["tests"]
    recorded = _baseline(skips=[{**entry}])

    gate = _run_gate(tmp_path, recorded, report, exit_code)
    assert gate.returncode == 0, gate.stdout + gate.stderr

    changed = _baseline(skips=[{**entry, "detail": "needs another DSN"}])
    gate = _run_gate(tmp_path, changed, report, exit_code)
    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "reason changed" in gate.stdout


def test_stale_entries_are_reported_without_blocking(tmp_path: Path) -> None:
    """An entry whose defect is gone must be visible, and must not fail the job."""
    report, exit_code = _run_pytest(tmp_path, PASSING)
    stale = _baseline(
        [
            {
                "test": "test_sample.py::test_fails",
                "phase": "call",
                "signature": "0000000000000000",
                "detail": "AssertionError: assert 1 == 2",
                "reason": "already fixed",
            }
        ],
        skips=[{"test": "test_sample.py::test_skips", "phase": "call", "detail": "needs a DSN"}],
    )

    gate = _run_gate(tmp_path, stale, report, exit_code)

    assert exit_code == 0
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "Stale baseline entries" in gate.stdout


def test_exit_one_without_a_recorded_failure_blocks(tmp_path: Path) -> None:
    """The report and the run disagree: nothing can be adjudicated."""
    report, exit_code = _run_pytest(tmp_path, PASSING)

    gate = _run_gate(tmp_path, _baseline(), report, 1)

    assert exit_code == 0
    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "records no failure" in gate.stderr


def test_exit_zero_with_failures_in_the_report_blocks(tmp_path: Path) -> None:
    """The other direction of the same disagreement."""
    report, _ = _run_pytest(tmp_path, FAILING)

    gate = _run_gate(tmp_path, _baseline(), report, 0)

    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "records failures" in gate.stderr


def test_interrupted_run_blocks(tmp_path: Path) -> None:
    """Exit 2 means the run itself failed, whatever the report says."""
    report, _ = _run_pytest(tmp_path, PASSING)

    gate = _run_gate(tmp_path, _baseline(), report, 2)

    assert gate.returncode == 1, gate.stdout + gate.stderr
    assert "the run itself failed" in gate.stderr


def test_old_baseline_schema_is_refused(tmp_path: Path) -> None:
    """A schema-1 baseline has no signatures, so it cannot adjudicate anything."""
    report, exit_code = _run_pytest(tmp_path, FAILING)

    gate = _run_gate(tmp_path, {"schema": 1, "entries": [], "skips": []}, report, exit_code)

    assert gate.returncode != 0
    assert "schema" in gate.stderr


def _run_recorder(
    tmp_path: Path, report: dict[str, Any], baseline: dict[str, Any], *extra: str
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            str(RECORDER),
            "--report",
            "report.json",
            "--baseline",
            "baseline.json",
            "--source",
            "test",
            *extra,
        ],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_recorder_keeps_written_reasons_and_refuses_new_failures(tmp_path: Path) -> None:
    """Re-recording must not launder a new failure into the baseline."""
    report, _ = _run_pytest(tmp_path, FAILING)
    (entry,) = report["tests"]
    previous = _baseline([{**entry, "reason": "defecto conocido", "recorded": "2027-01-02"}])

    refused = _run_recorder(tmp_path, report, _baseline())
    assert refused.returncode == 1
    assert "refusing to record a new failure" in refused.stdout

    accepted = _run_recorder(tmp_path, report, previous, "--accept-new")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    recorded = json.loads((tmp_path / "baseline.json").read_text(encoding="utf-8"))
    assert recorded["schema"] == 2
    assert recorded["entries"][0]["reason"] == "defecto conocido"
    assert recorded["entries"][0]["recorded"] == "2027-01-02"
    assert recorded["entries"][0]["signature"] == entry["signature"]


def test_recorder_refuses_a_missing_or_empty_report(tmp_path: Path) -> None:
    """An empty baseline recorded from a run that never happened exempts everything."""
    result = subprocess.run(
        [
            sys.executable,
            str(RECORDER),
            "--report",
            "absent.json",
            "--baseline",
            "baseline.json",
        ],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "not found" in result.stderr

    (tmp_path / "report.json").write_text(json.dumps({"schema": 2, "tests": []}), encoding="utf-8")
    empty = subprocess.run(
        [sys.executable, str(RECORDER), "--report", "report.json", "--baseline", "baseline.json"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert empty.returncode != 0
    assert "contains no tests" in empty.stderr
    assert not (tmp_path / "baseline.json").exists()


def test_recorder_requires_accept_new_and_a_reason_for_new_skips(tmp_path: Path) -> None:
    """A skip is a test that stopped running: recording it needs a written why."""
    report, _ = _run_pytest(tmp_path, NEW_SKIP)
    (entry,) = report["tests"]

    refused = _run_recorder(tmp_path, report, _baseline())
    assert refused.returncode == 1
    assert "refusing to record a new skip without --accept-new" in refused.stdout

    no_why = _run_recorder(tmp_path, report, _baseline(), "--accept-new")
    assert no_why.returncode == 1
    assert "without a written why" in no_why.stdout

    accepted = _run_recorder(
        tmp_path, report, _baseline(), "--accept-new", "--skip-why", "needs a DSN"
    )
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    recorded = json.loads((tmp_path / "baseline.json").read_text(encoding="utf-8"))
    assert recorded["skips"][0]["test"] == entry["test"]
    assert recorded["skips"][0]["why"] == "needs a DSN"

    # A group of skips can carry its own justification instead of the fallback.
    (tmp_path / "why.json").write_text(
        json.dumps({"needs a DSN": "the job provides it in its own step"}), encoding="utf-8"
    )
    grouped = _run_recorder(
        tmp_path, report, _baseline(), "--accept-new", "--skip-why-file", "why.json"
    )
    assert grouped.returncode == 0, grouped.stdout + grouped.stderr
    recorded = json.loads((tmp_path / "baseline.json").read_text(encoding="utf-8"))
    assert recorded["skips"][0]["why"] == "the job provides it in its own step"


def test_recorder_drops_entries_that_no_longer_fail(tmp_path: Path) -> None:
    """A fixed defect must leave the baseline, which is how #1627 empties it."""
    report, _ = _run_pytest(tmp_path, PASSING)
    previous = _baseline(
        [
            {
                "test": "test_sample.py::test_fails",
                "phase": "call",
                "signature": "0000000000000000",
                "detail": "AssertionError: assert 1 == 2",
                "reason": "fixed by #1627",
            }
        ]
    )

    result = _run_recorder(tmp_path, report, previous)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "dropped (no longer failing): test_sample.py::test_fails" in result.stdout
    recorded = json.loads((tmp_path / "baseline.json").read_text(encoding="utf-8"))
    assert recorded["entries"] == []
