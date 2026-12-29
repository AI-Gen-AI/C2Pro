"""TS-SEC-AI-EGRESS-001: authenticated project AI grant and revocation command."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


class ProjectAiGrantDenied(RuntimeError):
    """Do not disclose whether a foreign project or an assignment exists."""


class ProjectAiGrantBusy(RuntimeError):
    """The authorization could not change while the project was in use."""


class RevocationReason(StrEnum):
    CUSTOMER_WITHDREW = "customer_withdrew"
    SCOPE_CHANGED = "scope_changed"
    POLICY_HOLD = "policy_hold"


class ProjectAiAuthorization:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self,
        *,
        tenant: UUID,
        project: UUID,
        actor: UUID,
        customer_authorization_ref: UUID | None = None,
        revoked_for: RevocationReason | None = None,
        operator_identity: str | None = None,
    ) -> None:
        if (
            not self.session.in_transaction()
            or (customer_authorization_ref is None) == (revoked_for is None)
            or customer_authorization_ref == UUID(int=0)
        ):
            raise ProjectAiGrantDenied()
        try:
            actual_tenant = await self.session.scalar(
                text("SELECT current_setting('app.current_tenant', true)")
            )
            if actual_tenant != str(tenant):
                raise ProjectAiGrantDenied()
            # The trigger checks membership, active authenticated actor, and
            # interlocks with actual sends. Nothing can mutate past events.
            await self.session.execute(
                text("""
                INSERT INTO public.project_ai_authorization_events
                    (tenant_id,project_id,actor_id,kind,reason,customer_authorization_ref,
                     operator_identity)
                VALUES (:tenant,:project,:actor,:kind,:reason,:reference,:operator)
            """),
                {
                    "tenant": tenant,
                    "project": project,
                    "actor": actor,
                    "kind": "grant" if revoked_for is None else "revoke",
                    "reason": "customer_authorized" if revoked_for is None else revoked_for.value,
                    "reference": customer_authorization_ref,
                    "operator": operator_identity,
                },
            )
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "55P03":
                raise ProjectAiGrantBusy() from None
            if code in {"42501", "23503"}:
                raise ProjectAiGrantDenied() from None
            raise
