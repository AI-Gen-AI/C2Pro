"""Unit tests for the DSN-skip guard (tests/_dsn_skip_guard.py).

The guard decides, per skip, whether a missing DSN is acceptable here. These
tests pin that decision and nothing else: the conversion of a skip report into
a failure is exercised by every DSN-gated file in a job that sets
C2PRO_REQUIRE_DB, which is where the guard actually runs.
"""

from __future__ import annotations

import pytest

from tests import _dsn_skip_guard as guard


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        guard.REQUIRE_DB_ENV,
        guard.ALLOW_ENV,
        "C2PRO_REQUIRE_P0_SEC_ADMIN_DSN",
        "C2PRO_REQUIRE_C2PRO_MIGRATION_SCRATCH_DSN",
    ):
        monkeypatch.delenv(name, raising=False)


class TestReasonParsing:
    def test_names_every_dsn_variable_in_the_reason(self) -> None:
        reason = "set P0_SEC_ADMIN_DSN to a loopback admin DSN to run the full checkpoint gate"
        assert guard.dsn_variables(reason) == ("P0_SEC_ADMIN_DSN",)

    def test_reads_the_requires_form(self) -> None:
        reason = "requires C2PRO_MIGRATION_SCRATCH_DSN (a disposable *_test database)"
        assert guard.dsn_variables(reason) == ("C2PRO_MIGRATION_SCRATCH_DSN",)

    def test_no_variable_in_an_unrelated_skip(self) -> None:
        assert guard.dsn_variables("requires Docker, which is not available") == ()
        assert guard.dsn_variables("") == ()

    def test_a_non_database_dsn_is_not_a_database_skip(self) -> None:
        """SENTRY_DSN is SDK configuration, not a database."""
        assert guard.dsn_variables("requires a real Sentry DSN") == ()


class TestDecision:
    def test_off_by_default(self) -> None:
        """Local runs keep today's behaviour: the test skips."""
        assert guard.decision("set P0_SEC_ADMIN_DSN to a loopback admin DSN") == "off"

    @pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
    def test_enforced_when_the_database_must_exist(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv(guard.REQUIRE_DB_ENV, value)
        assert guard.decision("set P0_SEC_ADMIN_DSN to a loopback admin DSN") == "enforce"

    def test_report_only_mode_does_not_fail_the_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(guard.REQUIRE_DB_ENV, "report")
        assert guard.decision("requires C2PRO_MIGRATION_SCRATCH_DSN") == "report"

    def test_a_single_required_variable_is_enough(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The per-variable convention some files already use, honoured centrally."""
        monkeypatch.setenv("C2PRO_REQUIRE_C2PRO_MIGRATION_SCRATCH_DSN", "1")
        assert guard.decision("requires C2PRO_MIGRATION_SCRATCH_DSN") == "enforce"
        assert guard.decision("set P0_SEC_ADMIN_DSN to a loopback admin DSN") == "off"

    def test_unrelated_skips_are_never_touched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(guard.REQUIRE_DB_ENV, "1")
        assert guard.decision("requires Docker, which is not available") == "off"
        assert guard.decision("langgraph-checkpoint-postgres not installed") == "off"

    def test_allowlist_exempts_one_variable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(guard.REQUIRE_DB_ENV, "1")
        monkeypatch.setenv(guard.ALLOW_ENV, "P0_SEC_ADMIN_DSN")
        assert guard.decision("set P0_SEC_ADMIN_DSN to a loopback admin DSN") == "off"
        assert guard.decision("requires C2PRO_MIGRATION_SCRATCH_DSN") == "enforce"

    def test_allowlist_does_not_exempt_a_reason_with_another_variable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(guard.REQUIRE_DB_ENV, "1")
        monkeypatch.setenv(guard.ALLOW_ENV, "P0_SEC_ADMIN_DSN")
        reason = "set P0_SEC_ADMIN_DSN or C2PRO_MIGRATION_SCRATCH_DSN"
        assert guard.decision(reason) == "enforce"


class TestRegistration:
    def test_plugin_is_loaded_by_the_test_package(self) -> None:
        """A guard nobody registers is a comment."""
        import tests.conftest as conftest

        assert "tests._dsn_skip_guard" in conftest.pytest_plugins
