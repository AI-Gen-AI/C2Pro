"""Monthly rollover of the N4 spend caps.

``reserve_call`` refuses a window whose TENANT/PROJECT/DOCUMENT bucket is
absent for the current period, so a month with no provisioned caps stops every
analysis with ``BUDGET_OR_RESERVATION_UNAVAILABLE``. These tests pin the two
things that must never happen while fixing that: inventing a cap for a scope
that had none, and raising one that already exists.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from src.core.tasks import n4_budget_provisioning as rollover

TENANT = UUID("c30fe672-6654-4382-b7a4-e51cfc49c1b0")


class _Result:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def fetchall(self) -> list[Any]:
        return self._rows

    def mappings(self) -> _Result:
        return self


class _Session:
    def __init__(
        self,
        *,
        period: str = "2027-01",
        periods: list[str] | None = None,
        insert_rows: list[dict[str, str]] | None = None,
        tenants: list[UUID] | None = None,
    ) -> None:
        self._period = period
        self._periods = periods or []
        self._insert_rows = insert_rows or []
        self._tenants = tenants or []
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    async def scalar(self, statement: Any) -> str:
        return self._period

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.calls.append((sql, params))
        if "SELECT DISTINCT period_key" in sql:
            return _Result([(p,) for p in self._periods])
        if "SELECT DISTINCT tenant_id" in sql:
            return _Result([(t,) for t in self._tenants])
        if "INSERT INTO public.n4_budget_buckets" in sql:
            return _Result(self._insert_rows)
        raise AssertionError(f"unexpected statement: {sql}")


def test_previous_period_key_takes_the_newest_earlier_period() -> None:
    assert rollover.previous_period_key(
        ["2026-11", "2026-12", "2027-01", "2027-02"], "2027-01"
    ) == "2026-12"


def test_previous_period_key_ignores_invalid_and_future_periods() -> None:
    assert rollover.previous_period_key(["2026-12", "RUN", "", "2027-01"], "2027-01") == "2026-12"


def test_previous_period_key_is_none_without_history() -> None:
    assert rollover.previous_period_key([], "2027-01") is None
    assert rollover.previous_period_key(["2027-01"], "2027-01") is None


def test_previous_period_key_rejects_a_malformed_current_period() -> None:
    with pytest.raises(ValueError):
        rollover.previous_period_key(["2026-12"], "January")


@pytest.mark.asyncio
async def test_provision_skips_a_tenant_with_no_earlier_period() -> None:
    session = _Session(periods=["2027-01"])

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome == {
        "status": "skipped",
        "period": "2027-01",
        "source_period": None,
        "copied": {},
    }
    assert not [sql for sql, _ in session.calls if "INSERT INTO" in sql]


@pytest.mark.asyncio
async def test_provision_copies_the_previous_period_caps() -> None:
    session = _Session(
        periods=["2026-12"],
        insert_rows=[{"scope_kind": "TENANT"}, {"scope_kind": "PROJECT"}, {"scope_kind": "PROJECT"}],
    )

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome == {
        "status": "ok",
        "period": "2027-01",
        "source_period": "2026-12",
        "copied": {"TENANT": 1, "PROJECT": 2},
    }
    insert_sql, params = [call for call in session.calls if "INSERT INTO" in call[0]][0]
    assert params == {
        "tenant": str(TENANT),
        "current": "2027-01",
        "previous": "2026-12",
        "kinds": rollover.ROLLOVER_SCOPE_KINDS,
    }
    # Never raise a cap that already exists, and never invent one for a scope
    # that had none: the statement copies rows and does nothing on conflict.
    assert "ON CONFLICT DO NOTHING" in insert_sql
    assert "UPDATE" not in insert_sql.upper()


@pytest.mark.asyncio
async def test_provision_never_carries_the_run_scope_over() -> None:
    assert "RUN" not in rollover.ROLLOVER_SCOPE_KINDS
    session = _Session(periods=["2026-12"])

    await rollover.provision_period(session, tenant_id=TENANT)

    _, params = [call for call in session.calls if "INSERT INTO" in call[0]][0]
    assert params["kinds"] == ("TENANT", "PROJECT", "DOCUMENT")


@pytest.mark.asyncio
async def test_provision_uses_the_database_period_by_default() -> None:
    session = _Session(period="2027-03", periods=["2027-02"])

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome["period"] == "2027-03"
    assert outcome["source_period"] == "2027-02"


@pytest.mark.asyncio
async def test_provision_all_tenants_runs_each_tenant_and_counts() -> None:
    other = UUID("11111111-2222-3333-4444-555555555555")
    session = _Session(
        periods=["2026-12"],
        insert_rows=[{"scope_kind": "TENANT"}],
        tenants=[TENANT, other],
    )

    outcome = await rollover.provision_all_tenants(session)

    assert outcome == {"status": "ok", "period": "2027-01", "tenants": 2, "copied": 2, "skipped": 0}
