"""Audited one-shot operation: project document-AI consent (TS-SEC-AI-EGRESS-001).

The product surface for this consent is the project administration screen. This command exists for
the cases the screen cannot cover yet: the first grant of a pilot project, when there is still no
assigned project AI administrator and no registered customer authorization.

It never changes the privacy model. It only writes the same three tables the API writes, through
the same append-only trigger:

* ``project_ai_customer_authorizations`` — the customer's signed agreement, registered once with
  its evidence locator and validity window. The row is immutable except for its revocation.
* ``project_ai_admin_assignments`` — who may grant or revoke AI consent for the project.
* ``project_ai_authorization_events`` — the grant itself, with actor, timestamp and reference. The
  database trigger rejects it unless the actor is an assigned administrator and the referenced
  authorization is registered, not revoked and valid right now.

A revocation also prevails over a project declared synthetic (ADR-038): once the project has any
customer authorization history, the mark stops waiving the authorization, so the project needs a
live grant again before its documents are sent.

Usage
-----
    # Read-only: show the project's current consent state
    python apps/api/scripts/project_ai_consent.py --tenant-id <UUID> --project-id <UUID> --show

    # Dry-run: print the plan (no writes)
    python apps/api/scripts/project_ai_consent.py --tenant-id <UUID> --project-id <UUID> \
        --actor-id <UUID> --register-authorization --evidence-locator "DPA-2026-014#3.2" \
        --valid-from 2026-12-01T00:00:00+00:00 --valid-until 2027-12-01T00:00:00+00:00 \
        --assign-admin --dry-run

    # Apply: same command with --confirm
    ... --confirm

    # Grant against an authorization already registered
    python apps/api/scripts/project_ai_consent.py --tenant-id <UUID> --project-id <UUID> \
        --actor-id <UUID> --authorization-ref <UUID> --confirm

Exit codes
----------
    0  Success (or a dry-run that would have succeeded).
    1  Argument error: the plan cannot be built from what was given.
    2  Refused by the database or by a precondition (project, authorization or administrator).
    3  The command was not confirmed (``--confirm`` missing).

Never prints document content, tokens or personal data: only identifiers, labels and counts.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import text

from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    RevocationReason,
)

logger = structlog.get_logger()

MAX_EVIDENCE_LOCATOR = 256
MAX_VERIFIED_BY = 128
MAX_OPERATOR = 128


class ConsentRefused(RuntimeError):
    """A precondition of the operation does not hold; nothing is written."""


@dataclass(frozen=True)
class Plan:
    """What the command will do, built and validated before touching the database."""

    tenant_id: UUID
    project_id: UUID
    actor_id: UUID
    authorization_ref: UUID
    register_authorization: bool
    evidence_locator: str | None
    valid_from: datetime | None
    valid_until: datetime | None
    verified_by: str
    operator: str
    assign_admin: bool
    grant: bool
    revoke: bool
    reason: str | None
    steps: list[str] = field(default_factory=list)


def _parse_instant(raw: str | None, name: str) -> datetime | None:
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{name} is not an ISO-8601 instant: {raw}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{name} needs an explicit timezone offset")
    return parsed.astimezone(UTC)


def build_plan(args: argparse.Namespace, *, now: datetime | None = None) -> Plan:
    """Validate the arguments and describe the steps. No I/O, so this is directly testable."""
    now = now or datetime.now(UTC)
    register = bool(getattr(args, "register_authorization", False))
    authorization_ref = getattr(args, "authorization_ref", None)
    evidence_locator = (getattr(args, "evidence_locator", None) or "").strip()
    verified_by = (getattr(args, "verified_by", None) or "").strip()
    operator = (getattr(args, "operator", None) or "").strip()
    if not operator:
        raise ValueError("--operator is required: the audit event records who ran the command")
    if len(operator) > MAX_OPERATOR:
        raise ValueError(f"--operator is longer than {MAX_OPERATOR} characters")

    revoke = bool(getattr(args, "revoke", False))
    reason = (getattr(args, "reason", None) or "").strip() or None
    if revoke:
        if register or authorization_ref:
            raise ValueError("--revoke does not take an authorization reference or a registration")
        if reason not in {item.value for item in RevocationReason}:
            raise ValueError(
                "--revoke requires --reason, one of: "
                + ", ".join(item.value for item in RevocationReason)
            )

    if not revoke and not register and not authorization_ref:
        raise ValueError(
            "give --authorization-ref for an authorization already registered, "
            "or --register-authorization with --evidence-locator and its validity window"
        )
    if register and authorization_ref:
        raise ValueError("--register-authorization and --authorization-ref are mutually exclusive")
    if register and not evidence_locator:
        raise ValueError("--register-authorization requires --evidence-locator")
    if len(evidence_locator) > MAX_EVIDENCE_LOCATOR:
        raise ValueError(f"--evidence-locator is longer than {MAX_EVIDENCE_LOCATOR} characters")
    if register and not verified_by:
        raise ValueError("--register-authorization requires --verified-by (who verified the evidence)")
    if len(verified_by) > MAX_VERIFIED_BY:
        raise ValueError(f"--verified-by is longer than {MAX_VERIFIED_BY} characters")

    valid_from = _parse_instant(getattr(args, "valid_from", None), "--valid-from")
    valid_until = _parse_instant(getattr(args, "valid_until", None), "--valid-until")
    if register:
        if valid_from is None or valid_until is None:
            raise ValueError("--register-authorization requires --valid-from and --valid-until")
        if not valid_from < valid_until:
            raise ValueError("--valid-from must be earlier than --valid-until")
        if not valid_until > now:
            raise ValueError("--valid-until is already in the past")
        if valid_from > now:
            raise ValueError("--valid-from is in the future: the authorization would not be valid yet")

    reference = UUID(str(authorization_ref)) if authorization_ref else uuid4()
    assign_admin = bool(getattr(args, "assign_admin", False))
    grant = not bool(getattr(args, "no_grant", False))

    steps: list[str] = []
    if revoke:
        if assign_admin:
            steps.append("assign_project_ai_admin")
        steps.append("revoke_project_ai_consent")
        return Plan(
            tenant_id=UUID(str(args.tenant_id)),
            project_id=UUID(str(args.project_id)),
            actor_id=UUID(str(args.actor_id)),
            authorization_ref=UUID(int=0),
            register_authorization=False,
            evidence_locator=None,
            valid_from=None,
            valid_until=None,
            verified_by="",
            operator=operator,
            assign_admin=assign_admin,
            grant=False,
            revoke=True,
            reason=reason,
            steps=steps,
        )
    if register:
        steps.append("register_customer_authorization")
    if assign_admin:
        steps.append("assign_project_ai_admin")
    if grant:
        steps.append("grant_project_ai_consent")

    return Plan(
        tenant_id=UUID(str(args.tenant_id)),
        project_id=UUID(str(args.project_id)),
        actor_id=UUID(str(args.actor_id)),
        authorization_ref=reference,
        register_authorization=register,
        evidence_locator=evidence_locator or None,
        valid_from=valid_from,
        valid_until=valid_until,
        verified_by=verified_by,
        operator=operator,
        assign_admin=assign_admin,
        grant=grant,
        revoke=False,
        reason=None,
        steps=steps,
    )


async def _project_exists(session: Any, plan: Plan) -> bool:
    found = await session.scalar(
        text("SELECT 1 FROM public.projects WHERE tenant_id = :tenant AND id = :project"),
        {"tenant": plan.tenant_id, "project": plan.project_id},
    )
    return found is not None


async def _authorization_is_valid(session: Any, plan: Plan) -> bool:
    found = await session.scalar(
        text(
            """
            SELECT 1 FROM public.project_ai_customer_authorizations
            WHERE tenant_id = :tenant AND project_id = :project AND id = :reference
              AND revoked_at IS NULL
              AND valid_from <= clock_timestamp() AND clock_timestamp() < valid_until
            """
        ),
        {"tenant": plan.tenant_id, "project": plan.project_id, "reference": plan.authorization_ref},
    )
    return found is not None


async def _is_project_ai_admin(session: Any, plan: Plan) -> bool:
    found = await session.scalar(
        text(
            """
            SELECT 1 FROM public.project_ai_admin_assignments
            WHERE tenant_id = :tenant AND project_id = :project AND user_id = :actor
            """
        ),
        {"tenant": plan.tenant_id, "project": plan.project_id, "actor": plan.actor_id},
    )
    return found is not None


async def apply_plan(session: Any, plan: Plan) -> dict[str, Any]:
    """Write the plan in one transaction. Refuses before writing when a precondition fails."""
    if not await _project_exists(session, plan):
        raise ConsentRefused("the project does not exist in this tenant")

    # Checked before any write: a grant by a non-administrator must not leave a registered
    # authorization or an assignment behind.
    if (
        (plan.grant or plan.revoke)
        and not plan.assign_admin
        and not await _is_project_ai_admin(session, plan)
    ):
        raise ConsentRefused(
            "the actor is not an assigned project AI administrator; pass --assign-admin to assign it"
        )

    if plan.register_authorization:
        await session.execute(
            text(
                """
                INSERT INTO public.project_ai_customer_authorizations
                    (tenant_id, project_id, id, evidence_locator, verified_by, valid_from, valid_until)
                VALUES (:tenant, :project, :reference, :locator, :verified_by, :valid_from, :valid_until)
                """
            ),
            {
                "tenant": plan.tenant_id,
                "project": plan.project_id,
                "reference": plan.authorization_ref,
                "locator": plan.evidence_locator,
                "verified_by": plan.verified_by,
                "valid_from": plan.valid_from,
                "valid_until": plan.valid_until,
            },
        )
    elif not plan.revoke and not await _authorization_is_valid(session, plan):
        raise ConsentRefused(
            "the referenced customer authorization is not registered, is revoked or is out of its validity window"
        )

    if plan.assign_admin:
        await session.execute(
            text(
                """
                INSERT INTO public.project_ai_admin_assignments (tenant_id, project_id, user_id)
                VALUES (:tenant, :project, :actor)
                ON CONFLICT DO NOTHING
                """
            ),
            {"tenant": plan.tenant_id, "project": plan.project_id, "actor": plan.actor_id},
        )

    if plan.revoke:
        if not await _is_project_ai_admin(session, plan):
            raise ConsentRefused(
                "the actor is not an assigned project AI administrator; pass --assign-admin to assign it"
            )
        await ProjectAiAuthorization(session).record(
            tenant=plan.tenant_id,
            project=plan.project_id,
            actor=plan.actor_id,
            revoked_for=RevocationReason(plan.reason or ""),
            operator_identity=plan.operator,
        )

    if plan.grant:
        if not await _is_project_ai_admin(session, plan):
            raise ConsentRefused(
                "the actor is not an assigned project AI administrator; pass --assign-admin to assign it"
            )
        # Same command object the API uses: the append-only trigger audits actor, time and reference.
        await ProjectAiAuthorization(session).record(
            tenant=plan.tenant_id,
            project=plan.project_id,
            actor=plan.actor_id,
            customer_authorization_ref=plan.authorization_ref,
            operator_identity=plan.operator,
        )

    await session.commit()
    return {
        "project_id": str(plan.project_id),
        "authorization_ref": str(plan.authorization_ref),
        "steps": plan.steps,
        "evidence_locator": plan.evidence_locator,
        "valid_from": plan.valid_from.isoformat() if plan.valid_from else None,
        "valid_until": plan.valid_until.isoformat() if plan.valid_until else None,
        "actor_id": str(plan.actor_id),
        "operator": plan.operator,
    }


async def describe_state(session: Any, tenant_id: UUID, project_id: UUID) -> dict[str, Any]:
    """Read-only summary of the project's consent, without evidence text or document content."""
    rows = (
        await session.execute(
            text(
                """
                SELECT kind, decided_at, customer_authorization_ref
                FROM public.project_ai_authorization_events
                WHERE tenant_id = :tenant AND project_id = :project
                ORDER BY project_sequence DESC
                LIMIT 1
                """
            ),
            {"tenant": tenant_id, "project": project_id},
        )
    ).all()
    authorizations = (
        await session.execute(
            text(
                """
                SELECT id, evidence_locator, valid_from, valid_until,
                       (revoked_at IS NULL AND valid_from <= clock_timestamp()
                        AND clock_timestamp() < valid_until) AS currently_valid
                FROM public.project_ai_customer_authorizations
                WHERE tenant_id = :tenant AND project_id = :project
                ORDER BY valid_until DESC
                """
            ),
            {"tenant": tenant_id, "project": project_id},
        )
    ).all()
    admins = await session.scalar(
        text(
            "SELECT count(*) FROM public.project_ai_admin_assignments "
            "WHERE tenant_id = :tenant AND project_id = :project"
        ),
        {"tenant": tenant_id, "project": project_id},
    )
    last = rows[0] if rows else None
    return {
        "project_id": str(project_id),
        "last_decision": (
            {
                "kind": last[0],
                "decided_at": last[1].isoformat() if last[1] is not None else None,
                "authorization_ref": str(last[2]) if last[2] is not None else None,
            }
            if last is not None
            else None
        ),
        "authorizations": [
            {
                "id": str(row[0]),
                "evidence_locator": row[1],
                "valid_from": row[2].isoformat() if row[2] is not None else None,
                "valid_until": row[3].isoformat() if row[3] is not None else None,
                "currently_valid": bool(row[4]),
            }
            for row in authorizations
        ],
        "assigned_admins": int(admins or 0),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audited project document-AI consent: register the customer authorization, "
        "assign the project AI administrator and record the grant.",
    )
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--actor-id", help="the administrator who decides; required unless --show")
    parser.add_argument(
        "--operator",
        help="identity of the person running this command (name or account); recorded in the audit event",
    )
    parser.add_argument("--authorization-ref", help="UUID of an authorization already registered")
    parser.add_argument(
        "--register-authorization",
        action="store_true",
        help="register a new customer authorization (requires --evidence-locator, --valid-from, --valid-until)",
    )
    parser.add_argument("--evidence-locator", help="where the signed agreement is filed (max 256 chars)")
    parser.add_argument("--verified-by", help="who verified the evidence (max 128 chars)")
    parser.add_argument("--valid-from", help="ISO-8601 instant with offset")
    parser.add_argument("--valid-until", help="ISO-8601 instant with offset")
    parser.add_argument(
        "--assign-admin",
        action="store_true",
        help="assign the actor as project AI administrator (idempotent)",
    )
    parser.add_argument("--no-grant", action="store_true", help="prepare only; do not record the grant")
    parser.add_argument(
        "--revoke",
        action="store_true",
        help="record a revocation instead of a grant; requires --reason",
    )
    parser.add_argument(
        "--reason",
        help="revocation reason: customer_withdrew, scope_changed or policy_hold",
    )
    parser.add_argument("--show", action="store_true", help="read-only: print the current state")
    parser.add_argument("--dry-run", action="store_true", help="print the plan and write nothing")
    parser.add_argument("--confirm", action="store_true", help="required to write")
    return parser


async def _run_with_session(args: argparse.Namespace) -> int:
    from src.core.database import get_session_with_tenant

    tenant_id = UUID(str(args.tenant_id))
    project_id = UUID(str(args.project_id))

    async with get_session_with_tenant(tenant_id) as session:
        if args.show:
            print(json.dumps(await describe_state(session, tenant_id, project_id), ensure_ascii=False))
            return 0

        if not args.actor_id:
            print("error: --actor-id is required unless --show", file=sys.stderr)
            return 1
        if not (args.operator or "").strip():
            print("error: --operator is required: the audit event records who ran the command", file=sys.stderr)
            return 1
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
                        "authorization_ref": str(plan.authorization_ref),
                        "operator": plan.operator,
                        "steps": plan.steps,
                        "revoke": plan.revoke,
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
        except ConsentRefused as exc:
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
        logger.error("project_ai_consent_failed", error=str(exc))
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
