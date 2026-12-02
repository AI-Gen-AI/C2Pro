"""A16c: ledger-backed N4 coverage eligibility, not candidate trust or authorization."""
from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import text

from src.analysis.domain.n4_failure_kinds import (
    HUMAN_WAIVED_GAP,
    N4_COVERAGE_SCHEMA_VERSION,
    N4_ITEM_DATA_COVERAGE_KEY,
    N4_METADATA_COVERAGE_KEY,
)

_PINS = ("analysis_n4_run_id", "analysis_n4_revision_id", "analysis_n4_source_sha256",
         N4_METADATA_COVERAGE_KEY)


class N4CoverageGapsError(Exception):
    code = "n4_coverage_gaps"

    def __init__(self, *, pending_windows: int) -> None:
        self.pending_windows = pending_windows
        super().__init__(
            "Final approval is blocked: N4 has open, incomplete, or inconsistent "
            f"section coverage ({pending_windows} unresolved sections)."
        )


async def lock_n4_approval_document(session: Any, *, tenant_id: UUID, document_id: UUID | None) -> None:
    """Serialize pin changes before the review/resume lock; never take a worker lease."""
    if document_id is None:
        return
    params = {"tenant": str(tenant_id), "document": str(document_id)}
    pinned = await session.scalar(text("""
        SELECT document_metadata ?| ARRAY['analysis_n4_run_id','analysis_n4_revision_id',
                                         'analysis_n4_source_sha256','analysis_n4_coverage']
          FROM public.documents WHERE tenant_id=CAST(:tenant AS uuid)
           AND id=CAST(:document AS uuid) FOR UPDATE
    """), params)
    if pinned:
        await session.execute(text("""
            SELECT document_id FROM public.document_processing_operations
             WHERE tenant_id=CAST(:tenant AS uuid) AND document_id=CAST(:document AS uuid)
             FOR UPDATE
        """), params)


async def n4_approvable(
    session: Any, *, tenant_id: UUID, project_id: UUID, document_id: UUID,
    metadata: dict[str, Any],
) -> bool:
    """Single positive predicate: exact current A12 pins, terminal ledger, no open liabilities."""
    run, revision, digest, coverage = (metadata.get(k) for k in _PINS)
    if not isinstance(coverage, dict) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return False
    try:
        if str(UUID(str(run))) != run or str(UUID(str(revision))) != revision:
            return False
    except (ValueError, TypeError):
        return False
    if (coverage.get("schema_version"), coverage.get("run_id"), coverage.get("source_sha256")) != (
        N4_COVERAGE_SCHEMA_VERSION, run, digest,
    ):
        return False
    rows = (await session.execute(text("""
        SELECT r.status AS run_status, r.total_windows, w.ordinal, w.status, w.blocked_reason,
               (w.committed_at IS NOT NULL AND w.findings_sha256 IS NOT NULL) AS has_result
          FROM public.n4_extraction_runs r
          JOIN public.documents d ON d.id=r.document_id AND d.tenant_id=r.tenant_id
           AND d.project_id=r.project_id
          JOIN public.document_revisions dr ON dr.tenant_id=r.tenant_id AND dr.document_id=r.document_id
           AND dr.revision_id=r.document_revision_id AND dr.project_id=r.project_id AND dr.valid_to IS NULL
          JOIN public.document_processing_operations op ON op.tenant_id=r.tenant_id
           AND op.document_id=r.document_id AND op.revision_id=r.document_revision_id
           AND op.stage='ANALYSIS' AND op.generation=r.generation AND op.fencing_token=r.fencing_token
          JOIN public.n4_extraction_windows w ON w.tenant_id=r.tenant_id AND w.run_id=r.run_id
         WHERE r.tenant_id=CAST(:tenant AS uuid) AND r.project_id=CAST(:project AS uuid)
           AND r.document_id=CAST(:document AS uuid) AND r.run_id=CAST(:run AS uuid)
           AND r.document_revision_id=CAST(:revision AS uuid) AND r.source_sha256=:digest
           AND d.document_metadata->>'analysis_n4_run_id'=CAST(CAST(:run AS uuid) AS text)
           AND d.document_metadata->>'analysis_n4_revision_id'=CAST(CAST(:revision AS uuid) AS text)
           AND d.document_metadata->>'analysis_n4_source_sha256'=:digest
           AND d.document_metadata->'analysis_n4_coverage'=CAST(:coverage AS jsonb)
           AND r.status IN ('COMPLETE','PARTIAL')
           AND NOT EXISTS (SELECT 1 FROM public.n4_usage_reservations u
             WHERE u.tenant_id=r.tenant_id AND u.run_id=r.run_id AND u.status IN ('RESERVED','UNKNOWN'))
         ORDER BY w.ordinal
    """), {"tenant": str(tenant_id), "project": str(project_id), "document": str(document_id),
           "run": run, "revision": revision, "digest": digest, "coverage": json.dumps(coverage)})).mappings().all()
    if not rows or [w["ordinal"] for w in rows] != list(range(rows[0]["total_windows"])):
        return False
    examined = sum(w["status"] == "EXAMINED" and w["has_result"] for w in rows)
    waived = [w["ordinal"] for w in rows if w["status"] == "BLOCKED" and w["blocked_reason"] == HUMAN_WAIVED_GAP]
    if (not examined or examined + len(waived) != len(rows)
            or any(w["blocked_reason"] in ("UNKNOWN", "UNCERTAIN_HOLD", "OPEN_LIABILITY",
                                           "UNVERIFIED_PROVIDER_IDENTITY", "ATTEMPT_ESCROW_EXCEEDED") for w in rows)
            or rows[0]["run_status"] != ("PARTIAL" if waived else "COMPLETE")
            or coverage.get("status") != ("COMPLETE_WITH_GAPS" if waived else "COMPLETE")
            or type(coverage.get("total_windows")) is not int or coverage["total_windows"] != len(rows)
            or type(coverage.get("examined_windows")) is not int or coverage["examined_windows"] != examined
            or coverage.get("gap_windows") != waived):
        return False
    gaps = coverage.get("gaps")
    return isinstance(gaps, list) and len(gaps) == len(waived) and all(
        isinstance(g, dict) and type(g.get("ordinal")) is int and g["ordinal"] == ordinal
        and g.get("resolution") == "CLOSED_MANUALLY" and g.get("closure_kind") == HUMAN_WAIVED_GAP
        and all(isinstance(g.get(k), str) and g[k].strip() for k in ("closed_by", "closed_reason", "closed_at"))
        for g, ordinal in zip(gaps, waived, strict=True)
    )


async def review_n4_approvable(
    session: Any, *, tenant_id: UUID, review_row_id: UUID, document_id: UUID | None,
    for_update: bool = False,
) -> bool | None:
    """Read exact review and document, never a request-supplied coverage projection.

    None means a legacy/non-N4 review. A pinned document with missing or
    inconsistent review coverage fails closed, not legacy-compatible.
    """
    params = {"tenant": str(tenant_id), "review": str(review_row_id)}
    query = """
        SELECT document_id, project_id, review_metadata, item_data
          FROM public.review_items WHERE tenant_id=CAST(:tenant AS uuid)
           AND id=CAST(:review AS uuid)
    """
    review = (await session.execute(text(query + (" FOR UPDATE" if for_update else "")), params)).mappings().one_or_none()
    if review is None:
        return False
    review_metadata = review["review_metadata"] or {}
    item_data = review["item_data"] or {}
    has_coverage = N4_METADATA_COVERAGE_KEY in review_metadata or N4_ITEM_DATA_COVERAGE_KEY in item_data
    pins = None
    if review["document_id"] is not None:
        pins = (await session.execute(text("""
            SELECT project_id,
                   document_metadata ?| ARRAY['analysis_n4_run_id','analysis_n4_revision_id',
                                               'analysis_n4_source_sha256','analysis_n4_coverage'] AS pinned,
                   document_metadata->'analysis_n4_run_id' AS analysis_n4_run_id,
                   document_metadata->'analysis_n4_revision_id' AS analysis_n4_revision_id,
                   document_metadata->'analysis_n4_source_sha256' AS analysis_n4_source_sha256,
                   document_metadata->'analysis_n4_coverage' AS analysis_n4_coverage
              FROM public.documents WHERE tenant_id=CAST(:tenant AS uuid)
               AND id=CAST(:document AS uuid)
        """), params | {"document": str(review["document_id"])})).mappings().one_or_none()
    if not has_coverage and (pins is None or not pins["pinned"]):
        return None
    if (pins is None or document_id != review["document_id"] or review["project_id"] is None
            or pins["project_id"] != review["project_id"]):
        return False
    coverage = pins[N4_METADATA_COVERAGE_KEY]
    if (not isinstance(coverage, dict) or review_metadata.get(N4_METADATA_COVERAGE_KEY) != coverage
            or item_data.get(N4_ITEM_DATA_COVERAGE_KEY) != coverage):
        return False
    return await n4_approvable(
        session, tenant_id=tenant_id, project_id=review["project_id"],
        document_id=document_id, metadata=dict(pins),
    )


async def require_current_n4_approval(
    session: Any, *, tenant_id: UUID, review_row_id: UUID, document_id: UUID | None,
) -> None:
    """Caller holds document/operation locks through its decision transaction."""
    if await review_n4_approvable(
        session, tenant_id=tenant_id, review_row_id=review_row_id, document_id=document_id, for_update=True,
    ) is False:
        raise N4CoverageGapsError(pending_windows=0)
