"""TS-SEC-AI-EGRESS-001: audited project mark for synthetic/test data (ADR-038).

A project marked as synthetic holds no client data, so there is no client whose authorization to
send documents to the AI provider could be obtained. The mark waives *only* that customer
authorization; the destination attestation, the project AI administrators and the consent screen
are unchanged. See ``docs/architecture/decisions/ADR-038-document-ai-authorization.md``.

The mark is an append-only declaration, not a mutable column: the latest declaration decides and
the row records who declared it, when, why and which operator ran the command. The database
trigger rejects anything but an active tenant administrator as the actor, so a project member
cannot exempt their own project.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


class SyntheticDeclarationKind(StrEnum):
    DECLARE = "declare"
    WITHDRAW = "withdraw"


class ProjectSyntheticDeclarationDenied(RuntimeError):
    """Do not disclose whether a foreign project or an administrator exists."""


class ProjectSyntheticDeclarationNotApplicable(RuntimeError):
    """The project has customer authorization history: the mark cannot waive it."""


class ProjectSyntheticDeclarationBusy(RuntimeError):
    """The declaration could not change while the project was in use."""


@dataclass(frozen=True, slots=True)
class ProjectSyntheticDeclarationState:
    """What the API and the operator command may show: no project or document content."""

    declared: bool
    kind: str | None = None
    declared_at: datetime | None = None
    operator_identity: str | None = None
    actor_id: UUID | None = None


async def read_project_synthetic_declared(
    session: AsyncSession, tenant_id: UUID, project_id: UUID
) -> bool:
    """True when the project's latest declaration marks it as synthetic.

    An unreadable answer is ``False``: the gate keeps requiring the customer authorization
    instead of exempting a project on a failed read.
    """
    kind: object = await session.scalar(
        text(
            """
            SELECT kind FROM public.project_synthetic_data_declarations
            WHERE tenant_id = :tenant AND project_id = :project
            ORDER BY declaration_sequence DESC
            LIMIT 1
            """
        ),
        {"tenant": tenant_id, "project": project_id},
    )
    return kind == SyntheticDeclarationKind.DECLARE.value


async def project_has_customer_authorization_history(
    session: AsyncSession, tenant_id: UUID, project_id: UUID
) -> bool:
    """True when the project has any customer authorization registered or decided.

    The mark waives the customer authorization only while the project has none: an authorization
    registered by operation, a grant and a revocation are all client history. So a revocation
    recorded after the mark prevails over it, and a marked project with history needs a live grant
    again before anything is sent.

    An unreadable answer keeps the requirement: only an explicit ``False`` means "no history",
    so the exemption is never granted on a value the query does not produce.
    """
    found = await session.scalar(
        text(
            """
            SELECT (EXISTS (SELECT 1 FROM public.project_ai_authorization_events
                            WHERE tenant_id = :tenant AND project_id = :project)
                 OR EXISTS (SELECT 1 FROM public.project_ai_customer_authorizations
                            WHERE tenant_id = :tenant AND project_id = :project))
            """
        ),
        {"tenant": tenant_id, "project": project_id},
    )
    return found is not False


async def read_project_synthetic_declaration(
    session: AsyncSession, tenant_id: UUID, project_id: UUID
) -> ProjectSyntheticDeclarationState:
    row = (
        await session.execute(
            text(
                """
                SELECT kind, declared_at, operator_identity, actor_id
                FROM public.project_synthetic_data_declarations
                WHERE tenant_id = :tenant AND project_id = :project
                ORDER BY declaration_sequence DESC
                LIMIT 1
                """
            ),
            {"tenant": tenant_id, "project": project_id},
        )
    ).first()
    if row is None:
        return ProjectSyntheticDeclarationState(declared=False)
    return ProjectSyntheticDeclarationState(
        declared=row[0] == SyntheticDeclarationKind.DECLARE.value,
        kind=row[0],
        declared_at=row[1],
        operator_identity=row[2],
        actor_id=row[3],
    )


class ProjectSyntheticDeclaration:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self,
        *,
        tenant: UUID,
        project: UUID,
        actor: UUID,
        kind: SyntheticDeclarationKind,
        reason: str,
        operator_identity: str,
    ) -> None:
        if not self.session.in_transaction() or not reason.strip() or not operator_identity.strip():
            raise ProjectSyntheticDeclarationDenied()
        try:
            actual_tenant = await self.session.scalar(
                text("SELECT current_setting('app.current_tenant', true)")
            )
            if actual_tenant != str(tenant):
                raise ProjectSyntheticDeclarationDenied()
            # The trigger checks tenant membership, the administrator role and the project lock.
            # Nothing can mutate past declarations.
            await self.session.execute(
                text("""
                INSERT INTO public.project_synthetic_data_declarations
                    (tenant_id,project_id,actor_id,operator_identity,kind,reason)
                VALUES (:tenant,:project,:actor,:operator,:kind,:reason)
            """),
                {
                    "tenant": tenant,
                    "project": project,
                    "actor": actor,
                    "operator": operator_identity,
                    "kind": kind.value,
                    "reason": reason.strip(),
                },
            )
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "55P03":
                raise ProjectSyntheticDeclarationBusy() from None
            if code == "23514":
                # The trigger refuses to declare a project that has customer authorization
                # history: a revocation recorded earlier must prevail over the mark.
                raise ProjectSyntheticDeclarationNotApplicable(
                    "the project has customer authorization history; the mark cannot waive it"
                ) from None
            if code in {"42501", "23503"}:
                raise ProjectSyntheticDeclarationDenied() from None
            raise
