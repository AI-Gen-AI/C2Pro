"""Read the project's *current* document-AI consent for retry decisions.

The stored ``analysis_blocker_code`` records why an attempt stopped; it is not evidence that the
project is still blocked. Once a project administrator grants consent, the marker is stale and a
retry must be allowed to run. This reader answers the live question the retry path needs:

    is there, right now, a grant whose customer authorization is still valid?

Same rule the read endpoint derives for the screen (``effective_consent``): the last append-only
decision is a grant, and the authorization it references is registered, not revoked and inside its
validity window. An unreadable answer is ``False``: retrying stays blocked rather than sending
documents out without proven consent.

A project declared synthetic (audited mark, ADR-038) needs no customer authorization at all, so
its documents are not blocked for lack of one. The mark does not apply once the project has
customer authorization history: a revocation recorded after the mark prevails over it.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.projects.adapters.persistence.project_synthetic_declaration import (
    project_has_customer_authorization_history,
    read_project_synthetic_declared,
)


async def read_ai_consent_granted(
    session: AsyncSession, tenant_id: UUID, project_id: UUID
) -> bool:
    if await read_project_synthetic_declared(
        session, tenant_id, project_id
    ) and not await project_has_customer_authorization_history(session, tenant_id, project_id):
        return True
    last = (
        await session.execute(
            text(
                """
                SELECT kind, customer_authorization_ref
                FROM public.project_ai_authorization_events
                WHERE tenant_id = :tenant AND project_id = :project
                ORDER BY project_sequence DESC
                LIMIT 1
                """
            ),
            {"tenant": tenant_id, "project": project_id},
        )
    ).first()
    if last is None or last[0] != "grant" or last[1] is None:
        return False
    valid = await session.scalar(
        text(
            """
            SELECT 1 FROM public.project_ai_customer_authorizations
            WHERE tenant_id = :tenant AND project_id = :project AND id = :reference
              AND revoked_at IS NULL
              AND valid_from <= clock_timestamp() AND clock_timestamp() < valid_until
            """
        ),
        {"tenant": tenant_id, "project": project_id, "reference": last[1]},
    )
    return valid is not None
