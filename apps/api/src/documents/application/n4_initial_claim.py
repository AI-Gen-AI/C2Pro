"""Durable, multi-worker one-shot claim for an N4-only INITIAL scope, built ONLY on existing PostgreSQL mechanisms.

* Serialization: a transaction-scoped advisory lock keyed by (tenant, project, scope digest) -- the same technique as
  ``document_revision_repository.lock_lineage`` -- so concurrent intakes of one scope serialize across workers even when
  their (not yet issued) document ids differ. It is released only by the final COMMIT/ROLLBACK of the intake transaction.
* Consumption proof (either suffices, both exact predicates; no scan, pagination, new table, ledger or tombstone):
  the committed marker in ``documents.document_metadata`` OR the retained ``scope_digest`` in the payload of the SAME
  ``revision.ingested`` event the intake already appends in its single transaction. ``project_events`` is append-only
  by source (``trg_project_events_immutable`` raises on any UPDATE/DELETE), so the event outlives the document row.
* Transaction authenticity: before locking, the tenant context (``SET LOCAL app.current_tenant``, installed once by
  ``get_session``) must still be present and equal to the tenant. Any intermediate commit would have discarded it (and
  released the lock), so its presence proves the claim and the final marker commit share ONE transaction.

Residuals (not certified physically -- no fixture, migration text or GUC proves behaviour on a live PostgreSQL):
privileged bypass of the append-only trigger (owner/superuser ``DISABLE TRIGGER``, ``session_replication_role``,
``TRUNCATE``, ``DROP``) and the real role/ACL/RLS configuration; an INSERT-capable actor could forge a matching event
(it can only SPEND the scope, i.e. fail closed).
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.application.n4_only_pilot_policy import INITIAL_KIND, N4OnlyInitialHold

_LOCK_SQL = text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:key AS text), 0))")
_TENANT_SQL = text("SELECT current_setting('app.current_tenant', true)")
_SPENT_SQL = text("""
    SELECT 1 FROM (
        SELECT 1 FROM documents
         WHERE tenant_id = CAST(:tenant AS uuid)
           AND project_id = CAST(:project AS uuid)
           AND document_metadata -> 'n4_only_pilot' ->> 'scope_kind' = :kind
           AND document_metadata -> 'n4_only_pilot' ->> 'scope_digest' = :digest
        UNION ALL
        SELECT 1 FROM project_events
         WHERE tenant_id = CAST(:tenant AS uuid)
           AND project_id = CAST(:project AS uuid)
           AND event_type = 'revision.ingested'
           AND payload -> 'n4_only_initial' ->> 'scope_digest' = :digest
    ) AS spent
    LIMIT 1
""")


class AdvisoryLockInitialClaim:
    """``InitialClaimOwner`` bound to the intake's own session (the same transaction as the final commit)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claim(self, *, tenant_id: UUID, project_id: UUID, scope_digest: str) -> bool:
        context = (await self._session.execute(_TENANT_SQL)).scalar_one_or_none()
        if context != str(tenant_id):
            raise N4OnlyInitialHold(
                "HOLD: tenant transaction context absent or not the request transaction; refusing to claim"
            )
        await self._session.execute(
            _LOCK_SQL, {"key": f"n4_only_initial_scope:{tenant_id}:{project_id}:{scope_digest}"},
        )
        spent = (await self._session.execute(_SPENT_SQL, {
            "tenant": str(tenant_id), "project": str(project_id), "kind": INITIAL_KIND, "digest": scope_digest,
        })).scalar_one_or_none()
        return spent is None
