"""The monthly rollover against PostgreSQL: RLS, the copy and the one-shot marker.

The unit tests fix the shape of the statements. This one proves the two things
only a real database can answer: that the sweep sets `app.current_tenant` before
touching a FORCE RLS table, and that a cap an operator deleted on purpose is not
recreated by the next run.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import text

from src.core.tasks.n4_budget_provisioning import provision_period

PREVIOUS = "2026-12"
CURRENT = "2027-01"


async def _set_tenant(db, tenant_id: UUID) -> None:
    await db.execute(text("SELECT set_config('app.current_tenant', :t, false)"), {"t": str(tenant_id)})


async def _seed_previous_cap(db, tenant_id: UUID) -> None:
    await _set_tenant(db, tenant_id)
    await db.execute(
        text(
            """
            INSERT INTO public.n4_budget_buckets
                (tenant_id, scope_kind, scope_id, period_key, cap_usd)
            VALUES (CAST(:t AS uuid), 'TENANT', CAST(:t AS uuid), :period, 10)
            ON CONFLICT DO NOTHING
            """
        ),
        {"t": str(tenant_id), "period": PREVIOUS},
    )
    await db.commit()


async def _cleanup(db, tenant_id: UUID) -> None:
    await _set_tenant(db, tenant_id)
    for table in ("n4_budget_buckets", "n4_budget_rollovers"):
        await db.execute(
            text(f"DELETE FROM public.{table} WHERE tenant_id = CAST(:t AS uuid)"),  # noqa: S608 - fixed names
            {"t": str(tenant_id)},
        )
    await db.commit()


@pytest.mark.asyncio
async def test_rollover_copies_the_previous_period_once_and_never_resurrects_a_deleted_cap(
    db, test_tenant
) -> None:
    tenant_id = test_tenant.id
    await _cleanup(db, tenant_id)
    try:
        await _seed_previous_cap(db, tenant_id)

        first = await provision_period(db, tenant_id=tenant_id, current_period=CURRENT)
        await db.commit()

        assert first["status"] == "ok"
        assert first["copied"] == {"TENANT": 1}
        copied = await db.scalar(
            text(
                """
                SELECT count(*) FROM public.n4_budget_buckets
                 WHERE tenant_id = CAST(:t AS uuid) AND period_key = :period
                """
            ),
            {"t": str(tenant_id), "period": CURRENT},
        )
        assert copied == 1

        # An operator stops the spending by deleting the current period's cap.
        await _set_tenant(db, tenant_id)
        await db.execute(
            text(
                """
                DELETE FROM public.n4_budget_buckets
                 WHERE tenant_id = CAST(:t AS uuid) AND period_key = :period
                """
            ),
            {"t": str(tenant_id), "period": CURRENT},
        )
        await db.commit()

        second = await provision_period(db, tenant_id=tenant_id, current_period=CURRENT)
        await db.commit()

        assert second["status"] == "already_provisioned"
        still_deleted = await db.scalar(
            text(
                """
                SELECT count(*) FROM public.n4_budget_buckets
                 WHERE tenant_id = CAST(:t AS uuid) AND period_key = :period
                """
            ),
            {"t": str(tenant_id), "period": CURRENT},
        )
        assert still_deleted == 0
    finally:
        await _cleanup(db, tenant_id)


@pytest.mark.asyncio
async def test_rollover_sets_the_tenant_so_a_force_rls_table_is_readable(db, test_tenant) -> None:
    """Without `app.current_tenant` the periods query returns nothing and the run skips."""

    tenant_id = test_tenant.id
    await _cleanup(db, tenant_id)
    try:
        await _seed_previous_cap(db, tenant_id)
        await db.execute(text("RESET app.current_tenant"))
        await db.commit()

        outcome = await provision_period(db, tenant_id=tenant_id, current_period=CURRENT)
        await db.commit()

        assert outcome["status"] == "ok"
        assert outcome["source_period"] == PREVIOUS
    finally:
        await _cleanup(db, tenant_id)
