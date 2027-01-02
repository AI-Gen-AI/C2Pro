"""Monthly rollover of the N4 spend caps.

``reserve_call`` refuses any window whose TENANT, PROJECT or DOCUMENT bucket is
absent for the current accounting period ("no implicit unlimited budget"), and
``_inherit_missing_subscopes`` can only derive child caps from a TENANT bucket
that already exists for that period. Nothing recreated those rows when the
accounting month changed, so the first analysis of a new month was blocked with
``BUDGET_OR_RESERVATION_UNAVAILABLE`` until an operator provisioned the period
by hand.

This task copies the caps of the newest provisioned period into the current
one. It is deliberately conservative:

* a scope that had no cap in the previous period gets none now: no implicit
  unlimited budget is ever created;
* caps are copied, never raised, and an existing row is left untouched;
* ``reserved_usd`` and ``spent_usd`` start at zero and are never copied;
* a period is provisioned once: ``n4_budget_rollovers`` records it, so a cap an
  operator deleted on purpose to stop the spending is not recreated;
* the period comes from the PostgreSQL clock, the same financial authority the
  reservation path uses, not from the worker clock.

``n4_budget_buckets`` has FORCE ROW LEVEL SECURITY, so the task sets
``app.current_tenant`` for each tenant it visits. The tenant directory itself comes
from ``n4_ops.list_tenant_ids()`` (SECURITY DEFINER, ids only), because
``public.tenants`` is fail-closed under RLS: without that function a least-privilege
role sees no tenants at all. A run that cannot see any tenant reports
``no_tenants_visible`` instead of a silent ``ok``: an empty sweep must never look
like a successful one.

What happens between the period change and this run (days 1, 2 and 3 at 03:15 in
the service calendar): ``reserve_call`` keeps failing closed with
``BUDGET_OR_RESERVATION_UNAVAILABLE`` until the period is provisioned. No budget
is invented just because the month turned. The rollover can be run by hand with
the same entrypoint (``ops.provision_n4_budget_period``) without waiting for the
schedule. If Beat is not alive there is no automatic provisioning and the symptom
is that same analysis error; watching that the scheduler beats is separate work
(the heartbeat incident), not this task.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import bindparam, text

from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app

logger = structlog.get_logger()

_PERIOD = re.compile(r"\d{4}-\d{2}")
#: Child caps are derived from the TENANT cap by ``reserve_call`` itself; the
#: rollover only has to carry over the caps an administrator configured.
ROLLOVER_SCOPE_KINDS: tuple[str, ...] = ("TENANT", "PROJECT", "DOCUMENT")

_DB_PERIOD_SQL = text("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM')")

#: ``public.tenants`` sí tiene RLS (``20260205_0001_enable_rls_policies.py``) y desde
#: ``20260318_0002_fix_rls_policies_fail_closed.py`` su política de SELECT es fail-closed
#: (``id = NULLIF(current_setting('app.current_tenant', true), '')::uuid``): sin contexto no
#: se ve ninguna fila. Leer la tabla directamente, por tanto, solo funciona si el rol de
#: base de datos es el dueño (que no lleva FORCE RLS) o tiene BYPASSRLS; con un rol de
#: mínimo privilegio el barrido no veía ningún cliente y devolvía ``no_tenants_visible``.
#:
#: Por eso los clientes se listan con ``n4_ops.list_tenant_ids()``
#: (``20270101_0003_n4_tenant_directory.py``): una función SECURITY DEFINER que devuelve
#: solo los ids, con ``search_path`` fijo y EXECUTE únicamente para el rol del worker. La
#: política de ``tenants`` no se relaja: la tabla sigue cerrada y nadie gana acceso a sus
#: columnas. El barrido lee los tenants al principio, antes de fijar ninguno; si los leyera
#: después del primer ``set_config``, solo vería ese.
_TENANTS_SQL = text("SELECT tenant_id FROM n4_ops.list_tenant_ids() ORDER BY tenant_id")

_SET_TENANT_SQL = text("SELECT set_config('app.current_tenant', :tenant, false)")

_MARKER_SQL = text(
    """
    SELECT 1 FROM public.n4_budget_rollovers
     WHERE tenant_id = CAST(:tenant AS uuid) AND period_key = :period
    """
)

_MARK_MARKER_SQL = text(
    """
    INSERT INTO public.n4_budget_rollovers (tenant_id, period_key, source_period, copied)
    VALUES (CAST(:tenant AS uuid), :period, :previous, :copied)
    ON CONFLICT DO NOTHING
    """
)

_PERIODS_SQL = text(
    """
    SELECT DISTINCT period_key
      FROM public.n4_budget_buckets
     WHERE tenant_id = CAST(:tenant AS uuid)
       AND period_key ~ '^[0-9]{4}-[0-9]{2}$'
    """
)

_ROLLOVER_SQL = text(
    """
    INSERT INTO public.n4_budget_buckets
        (tenant_id, scope_kind, scope_id, period_key, cap_usd)
    SELECT tenant_id, scope_kind, scope_id, :current, cap_usd
      FROM public.n4_budget_buckets
     WHERE tenant_id = CAST(:tenant AS uuid)
       AND period_key = :previous
       AND scope_kind IN :kinds
    ON CONFLICT DO NOTHING
    RETURNING scope_kind
    """
).bindparams(bindparam("kinds", expanding=True))


def previous_period_key(periods: Iterable[str], current: str) -> str | None:
    """The newest provisioned period strictly before ``current``.

    ``None`` when the tenant has no earlier period, which must skip the
    rollover instead of inventing caps.
    """

    if not _PERIOD.fullmatch(current):
        raise ValueError("current period must be YYYY-MM")
    candidates = [p for p in periods if isinstance(p, str) and _PERIOD.fullmatch(p) and p < current]
    return max(candidates) if candidates else None


def _counted(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        kind = str(row["scope_kind"])
        counts[kind] = counts.get(kind, 0) + 1
    return counts


async def _set_tenant(session: Any, tenant_id: UUID) -> None:
    await session.execute(_SET_TENANT_SQL, {"tenant": str(tenant_id)})


async def provision_period(
    session: Any, *, tenant_id: UUID, current_period: str | None = None,
) -> dict[str, Any]:
    """Copy one tenant's previous caps into the current period, once."""

    period = current_period or str(await session.scalar(_DB_PERIOD_SQL))
    if not _PERIOD.fullmatch(period):
        raise ValueError("current period must be YYYY-MM")
    await _set_tenant(session, tenant_id)
    already = await session.scalar(_MARKER_SQL, {"tenant": str(tenant_id), "period": period})
    if already is not None:
        return {"status": "already_provisioned", "period": period, "source_period": None, "copied": {}}
    periods = [
        str(row[0])
        for row in (await session.execute(_PERIODS_SQL, {"tenant": str(tenant_id)})).fetchall()
    ]
    previous = previous_period_key(periods, period)
    if previous is None:
        logger.info(
            "n4_budget_rollover_skipped",
            tenant_id=str(tenant_id),
            period=period,
            reason="no earlier provisioned period",
        )
        return {"status": "skipped", "period": period, "source_period": None, "copied": {}}
    rows = (
        await session.execute(
            _ROLLOVER_SQL,
            {
                "tenant": str(tenant_id),
                "current": period,
                "previous": previous,
                "kinds": list(ROLLOVER_SCOPE_KINDS),
            },
        )
    ).mappings().fetchall()
    copied = _counted(rows)
    await session.execute(
        _MARK_MARKER_SQL,
        {
            "tenant": str(tenant_id),
            "period": period,
            "previous": previous,
            "copied": sum(copied.values()),
        },
    )
    logger.info(
        "n4_budget_rollover",
        tenant_id=str(tenant_id),
        period=period,
        source_period=previous,
        copied=copied,
    )
    return {"status": "ok", "period": period, "source_period": previous, "copied": copied}


async def provision_all_tenants(session: Any, *, current_period: str | None = None) -> dict[str, Any]:
    """Run the rollover for every tenant that has a provisioned history."""

    period = current_period or str(await session.scalar(_DB_PERIOD_SQL))
    tenants = [UUID(str(row[0])) for row in (await session.execute(_TENANTS_SQL)).fetchall()]
    if not tenants:
        # Un directorio vacío no es un barrido con éxito.
        logger.warning("n4_budget_rollover_no_tenants_visible", period=period)
        return {"status": "no_tenants_visible", "period": period, "tenants": 0, "copied": 0, "skipped": 0}
    results = [await provision_period(session, tenant_id=t, current_period=period) for t in tenants]
    return {
        "status": "ok",
        "period": period,
        "tenants": len(results),
        "copied": sum(sum(r["copied"].values()) for r in results),
        "skipped": sum(1 for r in results if r["status"] != "ok"),
    }


async def _run_rollover() -> dict[str, Any]:
    from src.core.database import get_raw_session, init_db

    result = init_db()
    if hasattr(result, "__await__"):
        await result
    async with get_raw_session() as session:
        outcome = await provision_all_tenants(session)
        await session.commit()
    return outcome


@celery_app.task(name="ops.provision_n4_budget_period")
def provision_n4_budget_period() -> dict[str, Any]:
    """Beat entry: carry the configured N4 caps into the new accounting month."""

    return run_async_db_task(_run_rollover())
