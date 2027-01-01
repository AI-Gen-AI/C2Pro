"""WP7 read-only pilot ledger preflight. Exit 0 only for ALLOW."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from .budget import BudgetDecision, money, require_budget


def parse_start(value: str) -> datetime:
    start = datetime.fromisoformat(value)
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("timezone required")
    return start.astimezone(UTC)


def pilot_config(env: Mapping[str, str]) -> tuple[UUID, Decimal]:
    expected = {
        "RAILWAY_PROJECT_NAME": "c2pro-projectgraph-pilot",
        "RAILWAY_ENVIRONMENT_NAME": "pilot",
        "C2PRO_N4_ENGINE": "review_global_v1",
        "C2PRO_N4_GRAPH_LEDGER_ENABLED": "1",
        "C2PRO_AI_MOCK": "0",
        "C2PRO_N12_MODE": "off",
    }
    if any(env.get(k) != v for k, v in expected.items()) or env.get(
        "RAILWAY_SERVICE_NAME"
    ) not in {"C2Pro-Integrated-UAT-API", "C2Pro-Integrated-UAT-Worker"}:
        raise ValueError("pilot config not verified")
    tenant = UUID(env["C2PRO_N4_UAT_APPROVED_TENANT_ID"])
    # Full run cap, not per-call cap: a retry can consume additional spend.
    estimate = money(Decimal(env["C2PRO_N4_GRAPH_RUN_USD"]))
    if not Decimal(0) < estimate <= Decimal(2):
        raise ValueError("unexpected run cap")
    return tenant, estimate


# tenants.ai_spend_current is a legacy float column; cast at the SQL boundary so the
# reconciliation compares exact numerics. money() stays strict (Decimal only).
TENANT_STATE_SQL = """
SELECT is_active,
       CAST(ai_spend_current AS numeric) AS counter_spent,
       CAST(ai_spend_reserved_usd AS numeric) AS counter_held,
       CURRENT_TIMESTAMP AS observed_at
FROM public.tenants WHERE id=CAST(:tenant AS uuid)
"""


LEDGER_SQL = """
WITH usage AS (
    SELECT status, reserved_usd, spent_usd AS paid, created_at, settled_at
    FROM public.n4_usage_reservations
    WHERE tenant_id=CAST(:tenant AS uuid)
    UNION ALL
    SELECT status, reserved_usd, billed_usd AS paid, created_at, settled_at
    FROM public.legacy_ai_usage_reservations
    WHERE tenant_id=CAST(:tenant AS uuid)
)
SELECT
    COALESCE(SUM(paid) FILTER (
        WHERE status='SETTLED' AND
        (created_at >= :since OR settled_at >= :since)
    ), 0) AS spent,
    COALESCE(SUM(paid) FILTER (WHERE status='SETTLED'), 0) AS historical_spent,
    COALESCE(SUM(reserved_usd) FILTER (WHERE status IN ('RESERVED','UNKNOWN')),0) AS held,
    COUNT(*) FILTER (WHERE status IN ('RESERVED','UNKNOWN')) AS open_count,
    COUNT(*) FILTER (
        WHERE status NOT IN ('SETTLED','RESERVED','UNKNOWN','CANCELED')
          OR reserved_usd IS NULL OR reserved_usd <= 0
          OR (status='SETTLED' AND (paid IS NULL OR paid < 0 OR settled_at IS NULL))
          OR (status<>'SETTLED' AND paid IS NOT NULL)
    ) AS invalid
FROM usage
"""


async def read_snapshot(tenant: UUID, since: datetime) -> dict:
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    dsn = make_url(os.environ["DATABASE_URL"])
    if dsn.get_backend_name() != "postgresql":
        raise ValueError("PostgreSQL required")
    engine = create_async_engine(dsn.set(drivername="postgresql+asyncpg"))
    try:
        async with engine.connect() as conn, conn.begin():
            await conn.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            )
            params = {"tenant": str(tenant), "since": since}
            await conn.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": str(tenant)},
            )
            state = (
                (
                    await conn.execute(
                        text(TENANT_STATE_SQL),
                        {"tenant": str(tenant)},
                    )
                )
                .mappings()
                .one()
            )
            if state["is_active"] is not True or since > state["observed_at"]:
                raise ValueError("inactive tenant or future experiment start")
            usage = (await conn.execute(text(LEDGER_SQL), params)).mappings().one()
            return dict(state, **usage)
    finally:
        await engine.dispose()


def assess(snapshot: Mapping[str, object], estimate: Decimal) -> tuple[dict, int]:
    spent = money(snapshot["spent"])
    historical = money(snapshot["historical_spent"])
    held = money(snapshot["held"])
    estimate = money(estimate)
    if estimate <= 0:
        raise ValueError("invalid estimate")
    count = snapshot["open_count"]
    if (
        type(count) is not int
        or count < 0
        or snapshot["invalid"] != 0
        or spent > historical
        or money(snapshot["counter_spent"]) > historical
        or money(snapshot["counter_held"]) != held
        or bool(held) != bool(count)
    ):
        raise ValueError("ledger reconciliation required")
    output = {
        "scope": "pilot_tenant_since_experiment_start",
        "spent_usd": str(spent),
        "reserved_usd": str(held),
        "estimate_usd": str(estimate),
        "projected_usd": str(spent + held + estimate),
        "can_continue": False,
    }
    try:
        require_budget(spent + held, estimate)
    except ValueError as exc:
        output["decision"] = str(exc)
        return output, 2 if str(exc) == BudgetDecision.PAUSE.value else 3
    if count:
        output["decision"] = "UNRECONCILED_RESERVATIONS"
        return output, 4
    output.update(decision=BudgetDecision.ALLOW.value, can_continue=True)
    return output, 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--since", required=True, help="Fixed experiment start, ISO 8601 with timezone"
    )
    args = parser.parse_args(argv)
    try:
        tenant, estimate = pilot_config(os.environ)
        snapshot = asyncio.run(read_snapshot(tenant, parse_start(args.since)))
        output, status = assess(snapshot, estimate)
    except Exception:  # noqa: BLE001 - never disclose DB errors or credentials
        output, status = {"decision": "UNVERIFIED_BUDGET", "can_continue": False}, 4
    print(json.dumps(output, sort_keys=True))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
