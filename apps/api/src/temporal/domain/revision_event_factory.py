"""Pure factory for the ``revision.ingested`` ProjectEvent (ADR-015).

Builds the material event that anchors a DocumentRevision to the append-only
project event log, establishing the correct lineage:

    DocumentRevision.revision_id -> ProjectEvent.source_revision_id

This module is deliberately pure: it must NOT open a DB session, commit, or
enqueue. Callers own persistence (revision + event in one transaction) and the
post-commit Celery enqueue.

Test Suite ID: TS-UT-DOC-REV-LINEAGE-001
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from src.temporal.domain.document_revision import DocumentRevision
from src.temporal.domain.project_event import ProjectEvent


def build_revision_ingested_event(
    *,
    document_id: UUID,
    project_id: UUID,
    tenant_id: UUID,
    revision: DocumentRevision,
    filename: str,
    actor: str | None,
    n4_only_initial_scope_digest: str | None = None,
) -> ProjectEvent:
    """Construct a revision.ingested ProjectEvent without any I/O side-effects.

    ``n4_only_initial_scope_digest`` retains, in this SAME event (no separate event/table), the exact scope digest that
    an N4-only INITIAL intake consumed. The event log is append-only, so this is the retained consumption evidence.
    Absent (normal upload, re-upload) the payload is byte-for-byte what it always was.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    payload: dict[str, object] = {
        "document_id": str(document_id),
        "revision_id": str(revision.revision_id),
        "rev_no": revision.rev_no,
        "blob_hash": revision.blob_hash,
        "filename": filename,
    }
    if n4_only_initial_scope_digest is not None:
        payload["n4_only_initial"] = {"scope_digest": n4_only_initial_scope_digest}
    return ProjectEvent(
        event_id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        event_type="revision.ingested",
        payload=payload,
        actor=actor,
        source_revision_id=revision.revision_id,
        occurred_at=now,
        created_at=now,
    )


__all__ = ["build_revision_ingested_event"]
