"""El traspaso mensual de topes N4 contra PostgreSQL real, en base desechable.

Requiere ``C2PRO_N4_SCRATCH_DSN`` terminado en ``_test`` y migrado con Alembic,
igual que ``test_n4_ledger_retries_pg.py``: la base del runner no pasa por las
migraciones, así que las tablas del libro N4 solo existen en la scratch.

Lo que se comprueba aquí y no se puede comprobar en un doble: que la lectura
funcione con FORCE RLS fijando ``app.current_tenant``, que el periodo se copie
una sola vez y que un tope borrado a propósito no reaparezca.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse
from uuid import UUID, uuid4

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.core.tasks.n4_budget_provisioning import provision_period

_DSN = os.environ.get("C2PRO_N4_SCRATCH_DSN", "")
if _DSN:
    assert urlparse(_DSN).path.rstrip("/").endswith("_test"), "scratch DB must end with _test"

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires disposable upgraded *_test PostgreSQL"),
]

PREVIOUS = "2026-12"
CURRENT = "2027-01"


async def _seed_tenant_and_previous_cap(tenant: UUID) -> None:
    conn = await asyncpg.connect(_DSN)
    try:
        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        await conn.execute(
            """
            INSERT INTO public.tenants (id, name, slug, subscription_plan,
                                        ai_budget_monthly, ai_spend_last_reset)
            VALUES ($1, 'N4 rollover scratch tenant', $2, 'free', 10, clock_timestamp())
            """,
            tenant,
            f"n4-rollover-{tenant.hex}",
        )
        await conn.execute(
            """
            INSERT INTO public.n4_budget_buckets
                (tenant_id, scope_kind, scope_id, period_key, cap_usd)
            VALUES ($1, 'TENANT', $1, $2, 10)
            """,
            tenant,
            PREVIOUS,
        )
    finally:
        await conn.close()


async def _cleanup(tenant: UUID) -> None:
    conn = await asyncpg.connect(_DSN)
    try:
        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        await conn.execute("DELETE FROM public.n4_budget_rollovers WHERE tenant_id = $1", tenant)
        await conn.execute("DELETE FROM public.n4_budget_buckets WHERE tenant_id = $1", tenant)
        await conn.execute("DELETE FROM public.tenants WHERE id = $1", tenant)
    finally:
        await conn.close()


async def _count_current(tenant: UUID) -> int:
    conn = await asyncpg.connect(_DSN)
    try:
        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        return await conn.fetchval(
            "SELECT count(*) FROM public.n4_budget_buckets "
            "WHERE tenant_id = $1 AND period_key = $2",
            tenant,
            CURRENT,
        )
    finally:
        await conn.close()


async def test_rollover_copies_once_and_never_resurrects_a_deleted_cap() -> None:
    tenant = uuid4()
    await _seed_tenant_and_previous_cap(tenant)
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), pool_pre_ping=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            first = await provision_period(session, tenant_id=tenant, current_period=CURRENT)
            await session.commit()

        assert first["status"] == "ok", first
        assert first["copied"] == {"TENANT": 1}
        assert await _count_current(tenant) == 1

        # An operator stops the spending by deleting the current period's cap.
        conn = await asyncpg.connect(_DSN)
        try:
            await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
            await conn.execute(
                "DELETE FROM public.n4_budget_buckets WHERE tenant_id = $1 AND period_key = $2",
                tenant,
                CURRENT,
            )
        finally:
            await conn.close()

        async with AsyncSession(engine, expire_on_commit=False) as session:
            second = await provision_period(session, tenant_id=tenant, current_period=CURRENT)
            await session.commit()

        assert second["status"] == "already_provisioned", second
        assert await _count_current(tenant) == 0
    finally:
        await engine.dispose()
        await _cleanup(tenant)


async def test_rollover_sets_the_tenant_so_the_force_rls_table_is_readable() -> None:
    """Sin `app.current_tenant` la lectura de periodos no ve nada y el run se salta."""

    tenant = uuid4()
    await _seed_tenant_and_previous_cap(tenant)
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), pool_pre_ping=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            outcome = await provision_period(session, tenant_id=tenant, current_period=CURRENT)
            await session.commit()

        assert outcome["status"] == "ok", outcome
        assert outcome["source_period"] == PREVIOUS
    finally:
        await engine.dispose()
        await _cleanup(tenant)


async def test_the_rollover_marker_is_invisible_outside_its_tenant() -> None:
    """FORCE RLS en la marca: sin `app.current_tenant` no hay fila, y con un tenant
    solo se ve la suya. Se comprueba con un rol sin privilegios, porque el dueño de
    la tabla y un superusuario se saltan RLS y no probarían nada.
    """

    tenant = uuid4()
    other = uuid4()
    await _seed_tenant_and_previous_cap(tenant)
    await _seed_tenant_and_previous_cap(other)
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), pool_pre_ping=True
    )
    conn = await asyncpg.connect(_DSN)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            assert (await provision_period(session, tenant_id=tenant, current_period=CURRENT))[
                "status"
            ] == "ok"
            assert (await provision_period(session, tenant_id=other, current_period=CURRENT))[
                "status"
            ] == "ok"
            await session.commit()

        if not await conn.fetchval("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"):
            pytest.skip("needs a superuser scratch DSN to switch to a non-privileged role")
        await conn.execute(
            """
            DO $do$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'n4_rls_probe') THEN
                    CREATE ROLE n4_rls_probe NOLOGIN;
                END IF;
            END $do$
            """
        )
        await conn.execute("GRANT SELECT ON public.n4_budget_rollovers TO n4_rls_probe")
        await conn.execute("SET ROLE n4_rls_probe")

        await conn.execute("SELECT set_config('app.current_tenant', '', false)")
        assert await conn.fetchval("SELECT count(*) FROM public.n4_budget_rollovers") == 0

        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        visible = [
            row["tenant_id"]
            for row in await conn.fetch("SELECT tenant_id FROM public.n4_budget_rollovers")
        ]
        assert visible == [tenant], visible
    finally:
        await conn.execute("RESET ROLE")
        await conn.close()
        await engine.dispose()
        await _cleanup(tenant)
        await _cleanup(other)
