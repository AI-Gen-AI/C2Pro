"""Operator-only pessimistic N4 settlement; never invokes a provider."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.analysis.adapters.persistence.n4_incremental_store import (
    N4LedgerError,
    settle_terminal_unknown_pessimistically,
    settle_unknown_pessimistically,
)
from src.core import processing_authority as processing


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--reservation", required=True, type=UUID)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= len(args.reason.strip()) <= 200 or len(args.reason) > 200:
        parser.error("--reason must contain 1-200 characters")
    return args


async def snapshot(session, params):
    reservation = (await session.execute(text("""
        SELECT u.reservation_id, u.status, u.reserved_usd, u.spent_usd,
               u.model_name, u.actual_model_name, u.actual_provider, r.run_id,
               r.document_id, r.document_revision_id, r.generation,
               r.fencing_token, r.status AS run_status, o.phase, o.outcome,
               o.generation AS op_generation, o.revision_id AS op_revision,
               o.stage, o.lease_expires_at, o.fencing_token AS op_fence,
               COALESCE(o.lease_expires_at > (clock_timestamp() AT TIME ZONE 'UTC'), false) AS lease_valid
          FROM public.n4_usage_reservations u
          JOIN public.n4_extraction_runs r USING (tenant_id, run_id)
          JOIN public.document_processing_operations o
            ON o.tenant_id=r.tenant_id AND o.document_id=r.document_id
          JOIN public.document_revisions dr ON dr.tenant_id=r.tenant_id
           AND dr.document_id=r.document_id AND dr.revision_id=r.document_revision_id
           AND dr.valid_to IS NULL
         WHERE u.tenant_id=CAST(:tenant AS uuid) AND u.reservation_id=CAST(:reservation AS uuid)
    """), params)).mappings().one_or_none()
    if reservation is None:
        raise N4LedgerError("reservation, current revision or processing operation unavailable")
    buckets = (await session.execute(text("""
        SELECT b.scope_kind, b.scope_id, b.period_key, b.reserved_usd, b.spent_usd
          FROM public.n4_usage_reservations u
          CROSS JOIN LATERAL jsonb_array_elements(u.bucket_scopes) AS s
          JOIN public.n4_budget_buckets b ON b.tenant_id=u.tenant_id
           AND b.scope_kind=s->>'kind' AND b.scope_id=CAST(s->>'id' AS uuid)
           AND b.period_key=s->>'period'
         WHERE u.tenant_id=CAST(:tenant AS uuid) AND u.reservation_id=CAST(:reservation AS uuid)
         ORDER BY b.scope_kind, b.scope_id, b.period_key
    """), params)).mappings().all()
    counter = (await session.execute(text("""
        SELECT ai_spend_reserved_usd AS reserved_usd, ai_spend_current AS spent_usd
          FROM public.tenants WHERE id=CAST(:tenant AS uuid)
    """), params)).mappings().one()
    return {"reservation": dict(reservation), "buckets": list(map(dict, buckets)),
            "counter": dict(counter)}


async def execute(engine, args):
    params = {"tenant": str(args.tenant), "reservation": str(args.reservation)}
    async with AsyncSession(engine) as session, session.begin():
        # A concurrent modification must fail rather than report a stale before/after pair.
        isolation = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
        await session.execute(text(isolation if args.apply else isolation + " READ ONLY"))
        await session.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"), params)
        before = await snapshot(session, params)
        row = before["reservation"]
        if row["status"] != "UNKNOWN":
            raise N4LedgerError("only an UNKNOWN reservation can be settled")
        terminal = row["phase"] == "FAILED"
        expected = {"run_status": "PARTIAL", "stage": "ANALYSIS",
                    "op_generation": row["generation"], "op_revision": row["document_revision_id"],
                    "op_fence": row["fencing_token"], "lease_valid": False}
        if not terminal:
            expected.update(phase="PENDING", outcome="incomplete", lease_expires_at=None)
        for field, value in expected.items():
            if row[field] != value:
                raise N4LedgerError(f"processing precondition {field}: expected {value}, got {row[field]}")
        if row["actual_provider"] not in ("openai", "anthropic", "gemini"):
            raise N4LedgerError("observed provider missing; no provider identity may be inferred")
        if not args.apply:
            return {"mode": "dry-run", "would_charge_usd": row["reserved_usd"],
                    "before": before, "after": before}
        if terminal:
            charged = await settle_terminal_unknown_pessimistically(
                session, tenant_id=args.tenant, reservation_id=args.reservation, reason=args.reason,
            )
            if charged != row["reserved_usd"]:
                raise N4LedgerError("settlement did not equal the full reservation")
            after = await snapshot(session, params)
            return {"mode": "applied", "charged_usd": charged, "reason": args.reason,
                    "before": before, "after": after}
        claim = await processing.acquire(
            session, tenant_id=args.tenant, document_id=row["document_id"],
            stage=processing.ProcessingStage.ANALYSIS, revision_id=row["document_revision_id"],
            generation=row["generation"],
        )
        if claim.authority is None:
            raise N4LedgerError(f"processing acquisition refused: {claim.outcome.value}")
        await session.execute(text("SELECT id FROM public.tenants WHERE id=CAST(:tenant AS uuid) FOR UPDATE"), params)
        before = await snapshot(session, params)
        row = before["reservation"]
        if (row["status"], row["run_status"], row["outcome"]) != ("UNKNOWN", "PARTIAL", "incomplete"):
            raise N4LedgerError("reservation or processing outcome changed before settlement")
        charged = await settle_unknown_pessimistically(
            session, authority=claim.authority, reservation_id=args.reservation,
            actual_provider=row["actual_provider"], reason=args.reason,
        )
        if charged != row["reserved_usd"]:
            raise N4LedgerError("settlement did not equal the full reservation")
        await processing.settle(
            session, claim.authority, phase=processing.ProcessingPhase.PENDING, outcome="incomplete",
        )
        after = await snapshot(session, params)
    return {"mode": "applied", "charged_usd": charged, "reason": args.reason,
            "before": before, "after": after}


async def run(args):
    dsn = make_url(os.environ["DATABASE_URL"])
    if dsn.get_backend_name() != "postgresql":
        raise ValueError("PostgreSQL required")
    engine = create_async_engine(dsn.set(drivername="postgresql+asyncpg"))
    try:
        return await execute(engine, args)
    finally:
        await engine.dispose()


def main(argv=None):
    args = parse_args(argv)
    try:
        result = asyncio.run(run(args))
    except (N4LedgerError, processing.ProcessingAuthorityLost) as exc:
        print(json.dumps({"status": "HOLD", "reason": str(exc)}))
        return 1
    except Exception as exc:
        print(json.dumps({"status": "HOLD", "reason": type(exc).__name__}))
        return 1
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
