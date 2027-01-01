"""Audited one-shot operation: mark a project as synthetic/test for document AI (ADR-038).

A project marked as synthetic holds no client data, so it does not need the client's authorization
to send its documents to the AI provider. Everything else in the gate stays: the destination
attestation (no training, minimum or zero retention) and the project AI administrators.

The mark never applies to a project with customer authorization history: once an authorization is
registered, granted or revoked for the project, the mark stops waiving it, and a revocation
prevails over the mark. Declaring such a project is refused, and the gate keeps requiring a live
grant. A synthetic project must hold synthetic data only: never upload real client documents to it.

Why a command and not a button: the mark must not be something any project member can set for
their own project, because that would remove the customer authorization without anyone's consent.
The database trigger only accepts an active tenant administrator as the actor, and this command
records which operator ran it. It writes the append-only table the gate reads:

* ``project_synthetic_data_declarations`` — one row per decision (declare or withdraw), with the
  actor, the operator identity, the reason and the instant. Past rows are immutable.

Usage
-----
    # Read-only: show the current mark
    python apps/api/scripts/project_synthetic_mark.py --tenant-id <UUID> --project-id <UUID> --show

    # Dry-run, then apply
    python apps/api/scripts/project_synthetic_mark.py --tenant-id <UUID> --project-id <UUID> \\
        --actor-id <UUID> --operator "ops:g2" --declare \\
        --reason "proyecto de prueba E2E con datos sintéticos" --dry-run
    ... --confirm

    # Withdraw the mark (the project needs the customer authorization again)
    python apps/api/scripts/project_synthetic_mark.py --tenant-id <UUID> --project-id <UUID> \\
        --actor-id <UUID> --operator "ops:g2" --withdraw --reason "pasa a piloto con cliente" \\
        --confirm

Exit codes
----------
    0  Success (or a dry-run that would have succeeded).
    1  Argument error: the plan cannot be built from what was given.
    2  Refused by the database or by a precondition (project, administrator role, project lock).
    3  The command was not confirmed (``--confirm`` missing).

Never prints document content, tokens or personal data: only identifiers, labels and counts.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text

from src.projects.adapters.persistence.project_synthetic_declaration import (
    ProjectSyntheticDeclaration,
    ProjectSyntheticDeclarationBusy,
    ProjectSyntheticDeclarationDenied,
    ProjectSyntheticDeclarationNotApplicable,
    ProjectSyntheticDeclarationState,
    SyntheticDeclarationKind,
    read_project_synthetic_declaration,
)

logger = structlog.get_logger()

MAX_OPERATOR = 128
MAX_REASON = 256


class MarkRefused(RuntimeError):
    """A precondition of the operation does not hold; nothing is written."""


@dataclass(frozen=True)
class Plan:
    tenant_id: UUID
    project_id: UUID
    actor_id: UUID
    operator: str
    kind: SyntheticDeclarationKind
    reason: str
    steps: list[str]


def build_plan(args: argparse.Namespace) -> Plan:
    """Validate the arguments and describe the operation. No I/O, so this is directly testable."""
    declare = bool(getattr(args, "declare", False))
    withdraw = bool(getattr(args, "withdraw", False))
    if declare == withdraw:
        raise ValueError("give exactly one of --declare or --withdraw")
    operator = (getattr(args, "operator", None) or "").strip()
    if not operator:
        raise ValueError("--operator is required: the audit row records who ran the command")
    if len(operator) > MAX_OPERATOR:
        raise ValueError(f"--operator is longer than {MAX_OPERATOR} characters")
    reason = (getattr(args, "reason", None) or "").strip()
    if not reason:
        raise ValueError("--reason is required: the audit row records why the mark changed")
    if len(reason) > MAX_REASON:
        raise ValueError(f"--reason is longer than {MAX_REASON} characters")
    if not getattr(args, "actor_id", None):
        raise ValueError("--actor-id is required: the mark is decided by a tenant administrator")

    kind = SyntheticDeclarationKind.DECLARE if declare else SyntheticDeclarationKind.WITHDRAW
    return Plan(
        tenant_id=UUID(str(args.tenant_id)),
        project_id=UUID(str(args.project_id)),
        actor_id=UUID(str(args.actor_id)),
        operator=operator,
        kind=kind,
        reason=reason,
        steps=[f"{kind.value}_project_synthetic_mark"],
    )


async def _project_exists(session: Any, plan: Plan) -> bool:
    found = await session.scalar(
        text("SELECT 1 FROM public.projects WHERE tenant_id = :tenant AND id = :project"),
        {"tenant": plan.tenant_id, "project": plan.project_id},
    )
    return found is not None


async def _actor_is_tenant_admin(session: Any, plan: Plan) -> bool:
    found = await session.scalar(
        text(
            """
            SELECT 1 FROM public.users
            WHERE tenant_id = :tenant AND id = :actor
              AND is_active AND role::text = 'admin'
            """
        ),
        {"tenant": plan.tenant_id, "actor": plan.actor_id},
    )
    return found is not None


async def apply_plan(session: Any, plan: Plan) -> dict[str, Any]:
    """Write the declaration in one transaction. Refuses before writing when a precondition fails."""
    if not await _project_exists(session, plan):
        raise MarkRefused("the project does not exist in this tenant")
    # Checked before the insert so a non-administrator never leaves an audit row behind.
    if not await _actor_is_tenant_admin(session, plan):
        raise MarkRefused(
            "the actor is not an active tenant administrator; the mark is not a project member action"
        )
    await ProjectSyntheticDeclaration(session).record(
        tenant=plan.tenant_id,
        project=plan.project_id,
        actor=plan.actor_id,
        kind=plan.kind,
        reason=plan.reason,
        operator_identity=plan.operator,
    )
    await session.commit()
    return {
        "project_id": str(plan.project_id),
        "kind": plan.kind.value,
        "actor_id": str(plan.actor_id),
        "operator": plan.operator,
        "reason": plan.reason,
        "steps": plan.steps,
    }


def describe_state(state: ProjectSyntheticDeclarationState) -> dict[str, Any]:
    return {
        "synthetic_declared": state.declared,
        "last_decision_kind": state.kind,
        "declared_at": state.declared_at.isoformat() if state.declared_at else None,
        "operator": state.operator_identity,
        "actor_id": str(state.actor_id) if state.actor_id else None,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audited project mark for synthetic/test data: exempts the customer "
        "authorization for document AI (ADR-038).",
    )
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--actor-id", help="the tenant administrator who decides; required unless --show")
    parser.add_argument("--operator", help="who runs this command (name or account); recorded")
    parser.add_argument(
        "--declare",
        action="store_true",
        help="mark the project as synthetic; refused if it has customer authorization history",
    )
    parser.add_argument("--withdraw", action="store_true", help="remove the mark")
    parser.add_argument("--reason", help=f"why the mark changes (max {MAX_REASON} chars)")
    parser.add_argument("--show", action="store_true", help="read-only: print the current mark")
    parser.add_argument("--dry-run", action="store_true", help="print the plan and write nothing")
    parser.add_argument("--confirm", action="store_true", help="required to write")
    return parser


async def _run_with_session(args: argparse.Namespace) -> int:
    from src.core.database import get_session_with_tenant

    tenant_id = UUID(str(args.tenant_id))
    project_id = UUID(str(args.project_id))

    async with get_session_with_tenant(tenant_id) as session:
        if args.show:
            state = await read_project_synthetic_declaration(session, tenant_id, project_id)
            print(json.dumps(describe_state(state), ensure_ascii=False))
            return 0
        try:
            plan = build_plan(args)
        except (ValueError, TypeError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "project_id": str(plan.project_id),
                        "actor_id": str(plan.actor_id),
                        "kind": plan.kind.value,
                        "operator": plan.operator,
                        "reason": plan.reason,
                        "steps": plan.steps,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if not args.confirm:
            print("error: refusing to write without --confirm (use --dry-run to preview)", file=sys.stderr)
            return 3
        try:
            summary = await apply_plan(session, plan)
        except (
            MarkRefused,
            ProjectSyntheticDeclarationDenied,
            ProjectSyntheticDeclarationBusy,
            ProjectSyntheticDeclarationNotApplicable,
        ) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({"applied": True, **summary}, ensure_ascii=False))
        return 0


async def _run(args: argparse.Namespace) -> int:
    """Open the database for the whole command.

    The session factory only exists after ``init_db()``: without it every call fails with
    "Database not initialized" before reaching PostgreSQL, so the command never runs.
    """
    from src.core.database import close_db, init_db

    await init_db()
    try:
        return await _run_with_session(args)
    finally:
        await close_db()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except Exception as exc:  # pragma: no cover - operator-facing failure path
        logger.error("project_synthetic_mark_failed", error=str(exc))
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
