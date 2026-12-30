#!/usr/bin/env python
"""Read-only Journey V1 pilot preflight; never grants paid admission.

Run inside each exact Railway UAT service. The actual ledger still reserves
atomically before each call. This snapshot is not a provider-console balance
or a substitute for B5/Presidency GO.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

CAP = Decimal("5")
WINDOW = Decimal("0.40")
API_ROOT = Path(__file__).resolve().parents[1]


class PreflightError(RuntimeError):
    """A pilot precondition failed; safe code only (no secrets)."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise PreflightError(code)


def check_config() -> tuple[Decimal, Decimal, int, int]:
    require(os.getenv("RAILWAY_PROJECT_NAME") == "c2pro-projectgraph-pilot", "PILOT_PROJECT")
    require(os.getenv("RAILWAY_ENVIRONMENT_NAME") == "pilot", "PILOT_ENVIRONMENT")
    require(
        os.getenv("RAILWAY_SERVICE_NAME")
        in {
            "C2Pro-Integrated-UAT-API",
            "C2Pro-Integrated-UAT-Worker",
        },
        "PILOT_SERVICE",
    )
    require((API_ROOT / "scripts/run_uat_api.sh").is_file(), "UAT_DOCKER_TARGET")
    require(os.getenv("C2PRO_N4_GRAPH_LEDGER_ENABLED") == "1", "LEDGER_DISABLED")
    require(os.getenv("C2PRO_N4_GRAPH_PRIMARY_PROVIDER") == "openai", "PRIMARY_PROVIDER")
    model = os.getenv("C2PRO_N4_MODEL", "")
    try:
        route = json.loads(os.getenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", ""))
        require(route["provider"] == "openai" and route["model"] == model, "N4_MODEL_ROUTE_MISMATCH")
    except (ValueError, KeyError, TypeError):
        raise PreflightError("N4_MODEL_ROUTE_INVALID") from None
    require(re.fullmatch(r".+-[0-9]{4}-[0-9]{2}-[0-9]{2}", model) is not None, "N4_MODEL_NOT_DATED")
    require(os.getenv("C2PRO_N12_MODE") == "off", "N12_NOT_OFF")
    require(os.getenv("C2PRO_AI_MOCK") == "0", "AI_MOCK_NOT_OFF")
    require(os.getenv("C2PRO_SKIP_HITL") == "0", "HITL_SKIP_NOT_OFF")
    require(os.getenv("C2PRO_DIRECT_FALLBACK_ENABLED", "0") == "0", "FALLBACK_NOT_OFF")
    require(shutil.which("tesseract") is not None, "TESSERACT_MISSING")
    try:
        from src.analysis.adapters.graph.n4_governed_bridge import _limits

        limits = _limits()
    except Exception:
        raise PreflightError("N4_LIMITS_INVALID") from None
    run, window, _, _ = limits
    profile = os.getenv("C2PRO_JV1_PROFILE", "pilot")
    require(profile in {"pilot", "smoke"}, "PILOT_PROFILE_INVALID")
    require(0 < run <= CAP and 0 < window <= min(run, WINDOW), "PILOT_LIMIT")
    if profile == "smoke":
        require(run <= Decimal("0.10"), "SMOKE_LIMIT")
    return limits


def _money(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (ValueError, ArithmeticError):
        raise PreflightError("INVALID_BUDGET_AMOUNT") from None
    require(amount.is_finite() and amount >= 0, "INVALID_BUDGET_AMOUNT")
    return amount


def check_budget(snapshot: dict, new_reservation: Decimal) -> dict[str, Decimal]:
    require(snapshot.get("tenant_active") is True, "TENANT_INACTIVE")
    cap = _money(snapshot["cap"])
    require(0 < cap <= CAP, "TENANT_LIMIT")
    active = _money(snapshot["active"])
    uncertain = _money(snapshot["uncertain"])
    held = _money(snapshot["counter_reserved"])
    require(held == active + uncertain, "RESERVATION_RECONCILIATION_REQUIRED")
    # Both ledgers share the global tenant hold. Do not add UNKNOWN again.
    # Preserve earlier pilot settlements across the monthly counter reset.
    settled = _money(snapshot["settled_before_reset"]) + max(
        _money(snapshot["settled_since_reset"]),
        _money(snapshot["counter_spent"]),
    )
    new = _money(new_reservation)
    require(new > 0, "INVALID_NEW_RESERVATION")
    total = settled + active + uncertain + new
    require(total <= cap, "PILOT_LIMIT_EXCEEDED")
    require(uncertain == 0, "UNCERTAIN_HOLD_RECONCILIATION_REQUIRED")
    return {
        "limit": cap,
        "settled": settled,
        "active_reservations": active,
        "uncertain_exposure": uncertain,
        "new_reservation": new,
        "total_after_reservation": total,
    }


def check_schema(expected: tuple[str, ...], current: tuple[str, ...]) -> None:
    require(
        bool(expected) and bool(current) and set(expected) == set(current), "ALEMBIC_HEAD_MISMATCH"
    )


async def _row(conn: AsyncConnection, query: str, params: dict):
    return (await conn.execute(text(query), params)).mappings().one_or_none()


async def read_snapshot(tenant: UUID, new: Decimal) -> dict[str, Decimal]:
    dsn = make_url(os.environ["DATABASE_URL"])
    require(dsn.get_backend_name() == "postgresql", "POSTGRES_REQUIRED")
    engine = create_async_engine(dsn.set(drivername="postgresql+asyncpg"))
    params = {"tenant": str(tenant)}
    config = Config(str(API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(API_ROOT / "alembic"))
    expected = ScriptDirectory.from_config(config).get_heads()
    try:
        async with engine.connect() as conn, conn.begin():
            await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            await conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            await conn.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"), params
            )
            current = (
                await conn.execute(text("SELECT version_num FROM public.alembic_version"))
            ).scalars()
            check_schema(tuple(expected), tuple(current))
            tenant_row = await _row(
                conn,
                """
                SELECT ai_budget_monthly AS cap, ai_spend_current AS counter_spent,
                       ai_spend_reserved_usd AS counter_reserved, is_active AS tenant_active,
                       ai_spend_last_reset AS reset_at
                FROM public.tenants WHERE id=CAST(:tenant AS uuid)
            """,
                params,
            )
            require(tenant_row is not None, "TENANT_BUDGET_MISSING")
            assert tenant_row is not None
            require(
                tenant_row["reset_at"] is not None or _money(tenant_row["counter_spent"]) == 0,
                "SPEND_COUNTER_EPOCH_UNKNOWN",
            )
            usage = await _row(
                conn,
                """
                WITH usage AS (
                    SELECT status, reserved_usd, spent_usd AS paid, settled_at
                    FROM public.n4_usage_reservations WHERE tenant_id=CAST(:tenant AS uuid)
                    UNION ALL
                    SELECT status, reserved_usd, billed_usd AS paid, settled_at
                    FROM public.legacy_ai_usage_reservations WHERE tenant_id=CAST(:tenant AS uuid)
                )
                SELECT
                    coalesce(sum(reserved_usd) FILTER (WHERE status='RESERVED'),0) AS active,
                    coalesce(sum(reserved_usd) FILTER (WHERE status='UNKNOWN'),0) AS uncertain,
                    coalesce(sum(paid) FILTER (WHERE status='SETTLED' AND
                        (CAST(:reset_at AS timestamp) IS NULL OR
                         settled_at < CAST(:reset_at AS timestamp))),0) AS settled_before_reset,
                    coalesce(sum(paid) FILTER (WHERE status='SETTLED' AND
                        settled_at >= CAST(:reset_at AS timestamp)),0) AS settled_since_reset,
                    count(*) FILTER (WHERE status='SETTLED' AND
                        (paid IS NULL OR settled_at IS NULL)) AS invalid
                FROM usage
            """,
                {**params, "reset_at": tenant_row["reset_at"]},
            )
            assert usage is not None
            require(usage["invalid"] == 0, "INCOMPLETE_SETTLED_LEDGER")
            bucket = await _row(
                conn,
                """
                SELECT cap_usd, spent_usd, reserved_usd
                FROM public.n4_budget_buckets WHERE tenant_id=CAST(:tenant AS uuid)
                    AND scope_kind='TENANT' AND scope_id=CAST(:tenant AS uuid)
                    AND period_key=to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM')
            """,
                params,
            )
            require(bucket is not None, "CURRENT_TENANT_BUCKET_MISSING")
            assert bucket is not None
            cap = _money(bucket["cap_usd"])
            require(
                0 < cap <= CAP
                and _money(bucket["spent_usd"]) + _money(bucket["reserved_usd"]) + new <= cap,
                "TENANT_BUCKET_LIMIT",
            )
            return check_budget({**tenant_row, **usage}, new)
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True, type=UUID)
    args = parser.parse_args()
    try:
        run, window, chars, overlap = check_config()
        approved = os.getenv("C2PRO_N4_UAT_APPROVED_TENANT_ID")
        require(not approved or approved == str(args.tenant_id), "TENANT_MISMATCH")
        result = asyncio.run(read_snapshot(args.tenant_id, window))
    except PreflightError as exc:
        print(json.dumps({"preflight": "HOLD", "reason": str(exc)}))
        return 1
    except Exception as exc:
        # Exceptions may contain DSNs, query parameters, or other credentials.
        print(json.dumps({"preflight": "HOLD", "reason": type(exc).__name__}))
        return 1
    print(
        json.dumps(
            {
                "preflight": "PASS",
                "run_usd": run,
                "window_usd": window,
                "window_chars": chars,
                "overlap_chars": overlap,
                **result,
            },
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
