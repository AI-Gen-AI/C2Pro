"""The DSN skip guard, exercised by a real pytest run.

TS-SEC-DSN-002. The guard rewrites a skip report in place, so a unit test that
calls its hook by hand proves nothing: it has to be loaded as a plugin by a
pytest process and judged by the exit code that process returns. Each mode the
module documents is one case here, with the positive control next to it.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[3]

GATED = """
import os
import pytest

DSN = os.environ.get("C2PRO_TEST_SAMPLE_DSN")

pytestmark = pytest.mark.skipif(
    not DSN, reason="requires a database (C2PRO_TEST_SAMPLE_DSN)"
)


def test_needs_the_database():
    assert DSN
"""

OTHER_SKIP = """
import pytest

pytestmark = pytest.mark.skipif(True, reason="requires Docker")


def test_needs_docker():
    assert True
"""


def _run(tmp_path: Path, body: str, **env: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "test_sample.py").write_text(body, encoding="utf-8")
    summary = tmp_path / "summary.md"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_sample.py",
            "-p",
            "tests._dsn_skip_guard",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(API_DIR),
            "PYTHONDONTWRITEBYTECODE": "1",
            "GITHUB_STEP_SUMMARY": str(summary),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_unset_keeps_the_old_behaviour(tmp_path: Path) -> None:
    """Locally, with no database, the test still skips."""
    result = _run(tmp_path, GATED)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SKIPPED" in result.stdout


def test_enforce_fails_the_dsn_skip(tmp_path: Path) -> None:
    """TS-SEC-DSN-002: where the database must exist, the skip is a failure."""
    result = _run(tmp_path, GATED, C2PRO_REQUIRE_DB="1")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "C2PRO_REQUIRE_DB says the database must exist" in result.stdout
    assert "C2PRO_TEST_SAMPLE_DSN" in result.stdout


def test_enforce_passes_when_the_dsn_is_there(tmp_path: Path) -> None:
    """Positive control: the guard never fails a test that actually ran."""
    result = _run(tmp_path, GATED, C2PRO_REQUIRE_DB="1", C2PRO_TEST_SAMPLE_DSN="postgresql://x")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SKIPPED" not in result.stdout


def test_report_mode_lists_the_skip_and_stays_green(tmp_path: Path) -> None:
    """A lane with the database but not every DSN shows the gap without failing."""
    result = _run(tmp_path, GATED, C2PRO_REQUIRE_DB="report")

    assert result.returncode == 0, result.stdout + result.stderr
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "DSN-gated skips (reported, not enforced)" in summary
    assert "test_needs_the_database" in summary


def test_allowlist_exempts_one_variable(tmp_path: Path) -> None:
    """An exemption is written down in the workflow that needs it."""
    result = _run(
        tmp_path, GATED, C2PRO_REQUIRE_DB="1", C2PRO_DSN_SKIP_ALLOW="C2PRO_TEST_SAMPLE_DSN"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SKIPPED" in result.stdout


def test_per_variable_requirement_fails_the_skip(tmp_path: Path) -> None:
    """The C2PRO_REQUIRE_<VAR> convention, honoured centrally."""
    result = _run(tmp_path, GATED, C2PRO_REQUIRE_C2PRO_TEST_SAMPLE_DSN="1")

    assert result.returncode == 1, result.stdout + result.stderr


def test_other_skips_are_left_alone(tmp_path: Path) -> None:
    """A skip that is not about a database is none of this guard's business."""
    result = _run(tmp_path, OTHER_SKIP, C2PRO_REQUIRE_DB="1")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SKIPPED" in result.stdout
