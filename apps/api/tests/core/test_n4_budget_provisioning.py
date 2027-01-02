"""Monthly rollover of the N4 spend caps.

``reserve_call`` refuses a window whose TENANT/PROJECT/DOCUMENT bucket is
absent for the current period, so a month with no provisioned caps stops every
analysis with ``BUDGET_OR_RESERVATION_UNAVAILABLE``. These tests pin the things
that must never happen while fixing that: inventing a cap for a scope that had
none, raising one that already exists, and recreating a cap an operator deleted
on purpose.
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
        already_provisioned: bool = False,
    ) -> None:
        self._period = period
        self._periods = periods or []
        self._insert_rows = insert_rows or []
        self._tenants = tenants or []
        self._already = already_provisioned
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    async def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        sql = str(statement)
        if "n4_budget_rollovers" in sql:
            return 1 if self._already else None
        return self._period

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.calls.append((sql, params))
        if "set_config" in sql:
            return _Result()
        if "SELECT DISTINCT period_key" in sql:
            return _Result([(p,) for p in self._periods])
        if "n4_ops.list_tenant_ids()" in sql:
            return _Result([(t,) for t in self._tenants])
        if "INSERT INTO public.n4_budget_buckets" in sql:
            return _Result(self._insert_rows)
        if "INSERT INTO public.n4_budget_rollovers" in sql:
            return _Result()
        raise AssertionError(f"unexpected statement: {sql}")


def test_previous_period_key_takes_the_newest_earlier_period() -> None:
    assert (
        rollover.previous_period_key(["2026-11", "2026-12", "2027-01", "2027-02"], "2027-01")
        == "2026-12"
    )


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
    assert not [sql for sql, _ in session.calls if "INSERT INTO public.n4_budget_buckets" in sql]


@pytest.mark.asyncio
async def test_provision_sets_the_tenant_before_touching_the_rls_table() -> None:
    """`n4_budget_buckets` has FORCE RLS: without the setting the sweep sees nothing."""

    session = _Session(periods=["2026-12"])

    await rollover.provision_period(session, tenant_id=TENANT)

    statements = [sql for sql, _ in session.calls]
    set_at = next(i for i, sql in enumerate(statements) if "set_config" in sql)
    read_at = next(i for i, sql in enumerate(statements) if "SELECT DISTINCT period_key" in sql)
    assert set_at < read_at


@pytest.mark.asyncio
async def test_provision_copies_the_previous_period_caps_and_marks_the_period() -> None:
    session = _Session(
        periods=["2026-12"],
        insert_rows=[
            {"scope_kind": "TENANT"},
            {"scope_kind": "PROJECT"},
            {"scope_kind": "PROJECT"},
        ],
    )

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome == {
        "status": "ok",
        "period": "2027-01",
        "source_period": "2026-12",
        "copied": {"TENANT": 1, "PROJECT": 2},
    }
    insert_sql, params = [
        call for call in session.calls if "INSERT INTO public.n4_budget_buckets" in call[0]
    ][0]
    assert params == {
        "tenant": str(TENANT),
        "current": "2027-01",
        "previous": "2026-12",
        "kinds": list(rollover.ROLLOVER_SCOPE_KINDS),
    }
    # Never raise a cap that already exists, and never invent one for a scope
    # that had none: the statement copies rows and does nothing on conflict.
    assert "ON CONFLICT DO NOTHING" in insert_sql
    assert "UPDATE" not in insert_sql.upper()
    # The period is marked so a deliberately deleted cap is not recreated.
    marker = [call for call in session.calls if "INSERT INTO public.n4_budget_rollovers" in call[0]]
    assert marker and marker[0][1]["copied"] == 3


@pytest.mark.asyncio
async def test_a_provisioned_period_is_never_provisioned_again() -> None:
    session = _Session(periods=["2026-12"], already_provisioned=True)

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome["status"] == "already_provisioned"
    assert not [sql for sql, _ in session.calls if "INSERT INTO public.n4_budget_buckets" in sql]


@pytest.mark.asyncio
async def test_provision_never_carries_the_run_scope_over() -> None:
    assert "RUN" not in rollover.ROLLOVER_SCOPE_KINDS
    session = _Session(periods=["2026-12"])

    await rollover.provision_period(session, tenant_id=TENANT)

    _, params = [
        call for call in session.calls if "INSERT INTO public.n4_budget_buckets" in call[0]
    ][0]
    assert params["kinds"] == ["TENANT", "PROJECT", "DOCUMENT"]


@pytest.mark.asyncio
async def test_provision_uses_the_database_period_by_default() -> None:
    session = _Session(period="2027-03", periods=["2027-02"])

    outcome = await rollover.provision_period(session, tenant_id=TENANT)

    assert outcome["period"] == "2027-03"
    assert outcome["source_period"] == "2027-02"


@pytest.mark.asyncio
async def test_an_empty_tenant_sweep_is_not_reported_as_ok() -> None:
    session = _Session(tenants=[])

    outcome = await rollover.provision_all_tenants(session)

    assert outcome == {
        "status": "no_tenants_visible",
        "period": "2027-01",
        "tenants": 0,
        "copied": 0,
        "skipped": 0,
    }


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


def _rollover_migration() -> Any:
    """La migración, importada como módulo suelto: no importa `alembic.op` en runtime."""

    import importlib.util
    import sys
    import types
    from pathlib import Path

    if "alembic" not in sys.modules:
        stub = types.ModuleType("alembic")
        stub.op = types.SimpleNamespace()  # type: ignore[attr-defined]
        sys.modules["alembic"] = stub
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "20270101_0002_n4_budget_rollovers.py"
    )
    spec = importlib.util.spec_from_file_location("n4_budget_rollovers_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_rollover_table_forces_rls_like_the_rest_of_the_n4_ledger() -> None:
    """La marca de un tenant no puede verse desde otro ni desde fuera de la app."""

    statements = "\n".join(_rollover_migration().UPGRADE_STATEMENTS)

    assert "ALTER TABLE public.n4_budget_rollovers ENABLE ROW LEVEL SECURITY" in statements
    assert "ALTER TABLE public.n4_budget_rollovers FORCE ROW LEVEL SECURITY" in statements
    assert "REVOKE ALL ON TABLE public.n4_budget_rollovers FROM PUBLIC" in statements


def test_the_rollover_policies_fail_closed_without_a_tenant() -> None:
    """Sin `app.current_tenant` la condición es NULL: ninguna fila, no todas."""

    statements = "\n".join(_rollover_migration().UPGRADE_STATEMENTS)
    condition = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"

    assert (
        "CREATE POLICY n4_budget_rollovers_select ON public.n4_budget_rollovers "
        f"FOR SELECT USING ({condition})" in statements
    )
    assert (
        "CREATE POLICY n4_budget_rollovers_insert ON public.n4_budget_rollovers "
        f"FOR INSERT WITH CHECK ({condition})" in statements
    )


def test_the_supabase_mirror_repeats_the_migration_exactly() -> None:
    from pathlib import Path

    migration = _rollover_migration()
    # apps/api/tests/core -> repo root is four levels up.
    mirror = (
        Path(__file__).resolve().parents[4] / "supabase" / "migrations" / migration.SUPABASE_MIRROR
    )

    assert mirror.read_text(encoding="utf-8") == migration.supabase_sql()


def test_the_beat_entry_dispatches_the_rollover_through_the_async_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El entrypoint de Beat encola el traspaso; no se ejecuta solo en el calendario."""

    dispatched: dict[str, Any] = {}

    async def fake_rollover() -> dict[str, Any]:
        return {"status": "ok", "period": "2027-01"}

    def fake_run(coro: Any) -> dict[str, Any]:
        dispatched["coroutine"] = coro
        coro.close()
        return {"status": "ok", "period": "2027-01"}

    monkeypatch.setattr(rollover, "_run_rollover", fake_rollover)
    monkeypatch.setattr(rollover, "run_async_db_task", fake_run)

    outcome = rollover.provision_n4_budget_period()

    assert outcome == {"status": "ok", "period": "2027-01"}
    assert dispatched["coroutine"] is not None


def _directory_migration() -> Any:
    """La migración del directorio, importada como módulo suelto."""

    import importlib.util
    import sys
    import types
    from pathlib import Path

    if "alembic" not in sys.modules:
        stub = types.ModuleType("alembic")
        stub.op = types.SimpleNamespace()  # type: ignore[attr-defined]
        sys.modules["alembic"] = stub
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "20270101_0003_n4_tenant_directory.py"
    )
    spec = importlib.util.spec_from_file_location("n4_tenant_directory_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_sweep_lists_tenants_through_the_directory_function() -> None:
    """El barrido no lee `public.tenants`: para un rol sin privilegios está cerrada."""

    sql = str(rollover._TENANTS_SQL)

    assert "n4_ops.list_tenant_ids()" in sql
    assert "public.tenants" not in sql


def test_the_directory_function_returns_ids_only_and_is_not_public() -> None:
    """SECURITY DEFINER, `search_path` fijo, solo ids y EXECUTE solo para el worker.

    La política de `public.tenants` no se toca: la tabla sigue fail-closed.
    """

    migration = _directory_migration()
    statements = "\n".join(migration.UPGRADE_STATEMENTS)

    assert "SECURITY DEFINER" in statements
    assert "SET search_path = public, pg_temp" in statements
    assert "RETURNS TABLE (tenant_id uuid)" in statements
    assert "SELECT t.id AS tenant_id" in statements
    assert "REVOKE ALL ON SCHEMA n4_ops FROM PUBLIC" in statements
    assert "REVOKE ALL ON FUNCTION n4_ops.list_tenant_ids() FROM PUBLIC" in statements
    assert "GRANT EXECUTE ON FUNCTION n4_ops.list_tenant_ids() TO c2pro_app" in statements
    assert "TO PUBLIC" not in statements.split("GRANT")[-1]
    # Nada de relajar la tabla: ni políticas nuevas ni cambios en `tenants`.
    assert "CREATE POLICY" not in statements
    assert "ALTER TABLE public.tenants" not in statements
    assert "DROP POLICY" not in statements


def test_the_directory_mirror_repeats_the_migration_exactly() -> None:
    from pathlib import Path

    migration = _directory_migration()
    mirror = (
        Path(__file__).resolve().parents[4] / "supabase" / "migrations" / migration.SUPABASE_MIRROR
    )

    assert mirror.read_text(encoding="utf-8") == migration.supabase_sql()
