"""Read exact version approvals as of the snapshot cutoff; no implicit trust."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.domain.contracts import StructuredSource
from src.health.domain.b10 import RevisionEvidence

# The immutable source and current trusted artifact alone are not sufficient.
# Match the human approval event, review pin, and the request's typed use.
_STRUCTURED_QUERY = """
    SELECT a.document_id, a.document_revision_id AS revision_id, a.payload->'structured_source' AS source,
           e.event_id, e.occurred_at
      FROM public.document_artifacts a
      JOIN public.document_revisions v ON (v.revision_id, v.document_id, v.project_id, v.tenant_id) =
                                         (a.document_revision_id, a.document_id, a.project_id, a.tenant_id)
      JOIN public.project_events e ON e.tenant_id=a.tenant_id AND e.project_id=a.project_id
        AND e.source_revision_id=v.revision_id AND e.event_type='structured_source.trust_decided'
        AND e.payload->>'decision'='APPROVE' AND e.payload->>'source_assessment'='HEALTH_USE_APPROVED'
        AND e.payload->>'authority'='EXPLICIT_HUMAN_STRUCTURED_SOURCE_TRUST'
        AND e.actor='user:' || (e.payload->>'decided_by')
        AND e.payload->>'artifact_id'=a.artifact_id::text
        AND e.payload->>'artifact_version'=a.artifact_version::text
        AND e.payload->>'artifact_hash'=a.artifact_hash
        AND e.payload->'health_use'=a.payload->'structured_source'->'health_use'
      JOIN public.review_items r ON r.id::text=e.payload->>'review_row_id' AND r.tenant_id=a.tenant_id
        AND r.project_id=a.project_id AND r.document_id=a.document_id
        AND r.review_metadata->'candidate_binding'->>'artifact_id'=a.artifact_id::text
        AND r.review_metadata->'structured_trust_decision'->>'event_id'=e.event_id::text
     WHERE a.tenant_id=:tenant AND a.project_id=:project
       AND a.trust_state='trusted' AND a.lifecycle_status='active'
       AND v.blob_hash=a.payload->'structured_source'->>'blob_sha256'
       AND e.occurred_at <= :cutoff
"""
_STRUCTURED = text(_STRUCTURED_QUERY)
_LOCKED_STRUCTURED = text(_STRUCTURED_QUERY + " FOR SHARE OF a")
_CONTRACT = text("""
    SELECT v.revision_id, r.id AS review_id, r.approved_at
      FROM public.document_artifacts a
      JOIN public.document_revisions v ON (v.revision_id, v.document_id, v.project_id, v.tenant_id) =
                                         (a.document_revision_id, a.document_id, a.project_id, a.tenant_id)
      JOIN public.documents d ON d.id=a.document_id AND d.tenant_id=a.tenant_id AND d.project_id=a.project_id
      JOIN public.review_items r ON r.tenant_id=a.tenant_id AND r.project_id=a.project_id
        AND r.document_id=a.document_id AND r.approved_by IS NOT NULL
        AND r.current_status::text IN ('APPROVED', 'CLOSED')
        AND r.review_metadata->'candidate_binding'->>'artifact_id'=a.artifact_id::text
        AND r.review_metadata->'candidate_binding'->>'artifact_version'=a.artifact_version::text
        AND r.review_metadata->'candidate_binding'->>'artifact_hash'=a.artifact_hash
     WHERE a.tenant_id=:tenant AND a.project_id=:project AND v.revision_id=:revision
        AND a.trust_state='trusted' AND a.lifecycle_status='active' AND d.document_type='contract'
        AND NOT (a.payload ? 'structured_source') AND r.approved_at <= :cutoff
""")


@dataclass(frozen=True)
class UseReceipt:
    document_id: UUID
    evidence: RevisionEvidence
    source: StructuredSource


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _expected_naive_utc(dt: datetime) -> datetime:
    return _utc(dt).replace(tzinfo=None)


async def read_health_source_receipts(
    session: AsyncSession, tenant: UUID, project: UUID, cutoff: datetime, *, lock_artifacts: bool = False,
) -> tuple[UseReceipt, ...]:
    rows = (
        (
            await session.execute(
                _LOCKED_STRUCTURED if lock_artifacts else _STRUCTURED,
                {"tenant": tenant, "project": project, "cutoff": _expected_naive_utc(cutoff)},
            )
        )
        .mappings()
        .all()
    )
    receipts = []
    for row in rows:
        try:
            source = StructuredSource.model_validate(row["source"])
        except ValidationError:
            continue
        if source.health_use is not None:
            receipts.append(
                UseReceipt(
                    row["document_id"],
                    RevisionEvidence(
                        revision_id=row["revision_id"],
                        locator=f"Aprobación de revisión {row['event_id']}",
                        observed_at=_utc(row["occurred_at"]),
                    ),
                    source,
                )
            )
    return tuple(receipts)


async def contract_receipt(
    session: AsyncSession, tenant: UUID, project: UUID, revision: UUID, cutoff: datetime
) -> RevisionEvidence | None:
    rows = (
        (
            await session.execute(
                _CONTRACT,
                {
                    "tenant": tenant,
                    "project": project,
                    "cutoff": _expected_naive_utc(cutoff),
                    "revision": revision,
                },
            )
        )
        .mappings()
        .all()
    )
    if len(rows) != 1:
        return None
    row = rows[0]
    return RevisionEvidence(
        revision_id=revision,
        locator=f"Revisión contractual aprobada {row['review_id']}",
        observed_at=_utc(row["approved_at"]),
    )
