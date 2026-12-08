"""PQ-HITL-04B2: provisional event persistence, not trusted-state settlement.

Unexposed adapter. Caller must supply authenticated reviewer and tenant
from server context, plus source identity verified against bound candidate.
Transaction lifetime belongs to caller; no endpoint or workflow resume.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.domain.trust import artifact_digest
from src.modules.hitl.domain.finding_decision import (
    FINDING_CLASSIFICATION_KEY,
    FindingDecisionDraft,
    FindingDecisionKind,
    stable_finding_id,
)
from src.modules.hitl.domain.finding_source_membership import (
    FindingSourceNotBound,
    verify_risk_source_membership,
)


class FindingDecisionIdentityError(ValueError):
    pass


class FindingDecisionRevisionConflict(RuntimeError):
    pass


class FindingDecisionIdempotencyConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class FindingDecisionWriteReceipt:
    event_id: UUID
    ledger_revision: int
    replayed: bool
    selective: bool = False


_LOCK = text("""
SELECT id, project_id, document_id, thread_id, checkpoint_id,
       lineage_generation, lineage_fencing_token, review_metadata
FROM public.review_items
WHERE id = cast(:review_row_id as uuid) AND tenant_id = cast(:tenant_id as uuid)
AND current_status::text IN ('PENDING_REVIEW_REQUIRED','PENDING_REVIEW_CONDITIONAL','ESCALATED')
FOR UPDATE
""")

_CANDIDATE_SOURCE = text("""
SELECT a.payload FROM public.document_artifacts a
JOIN public.document_processing_operations o
  ON o.document_id = a.document_id AND o.tenant_id = a.tenant_id
WHERE a.artifact_id = cast(:artifact_id as uuid)
  AND a.tenant_id = cast(:tenant_id as uuid)
  AND a.project_id = cast(:project_id as uuid)
  AND a.document_id = cast(:document_id as uuid)
  AND a.document_revision_id = cast(:revision_id as uuid)
  AND a.artifact_version = :artifact_version
  AND a.artifact_hash = :artifact_hash
  AND a.trust_state = 'proposed'
  AND o.revision_id = a.document_revision_id
  AND o.generation = :generation
  AND o.fencing_token = :fencing_token
  AND o.stage = 'ANALYSIS'
""")

_REPLAY = text("""
SELECT event_id, ledger_revision, tenant_id, review_row_id, document_id,
document_revision_id, artifact_id, artifact_version, artifact_hash,
generation, fencing_token, thread_id, checkpoint_id, finding_id,
source_item_id, source_ordinal, finding_kind, action, reviewer_id, reason, proposed_text, expected_ledger_revision
FROM public.hitl_finding_decisions
WHERE tenant_id = cast(:tenant_id as uuid)
AND review_row_id = cast(:review_row_id as uuid)
AND idempotency_key = :idempotency_key
""")

_CURRENT = text("""
SELECT coalesce(max(ledger_revision), 0) AS ledger_revision
FROM public.hitl_finding_decisions
WHERE tenant_id = cast(:tenant_id as uuid)
AND review_row_id = cast(:review_row_id as uuid)
""")

_APPEND = text("""
INSERT INTO public.hitl_finding_decisions (
  event_id, tenant_id, project_id, review_row_id, document_id, document_revision_id,
  artifact_id, artifact_version, artifact_hash, generation, fencing_token,
  thread_id, checkpoint_id, finding_id, source_item_id, source_ordinal,
  finding_kind, action, reviewer_id, created_by, reason, proposed_text,
  expected_ledger_revision, ledger_revision, idempotency_key
) VALUES (
  :event_id, :tenant_id, :project_id, :review_row_id, :document_id, :document_revision_id,
  :artifact_id, :artifact_version, :artifact_hash, :generation, :fencing_token,
  :thread_id, :checkpoint_id, :finding_id, :source_item_id, :source_ordinal,
  :finding_kind, :action, :reviewer_id, :created_by, :reason, :proposed_text,
  :expected_ledger_revision, :ledger_revision, :idempotency_key
) RETURNING event_id, ledger_revision
""")


# The existing append-only event owns action/author/time/reason. Its optional
# classification lives in the same review's JSONB, keyed by that exact event.
# Both writes share the review-row lock and caller-owned transaction.
_APPEND_CLASSIFICATION = text("""
UPDATE public.review_items
SET review_metadata = review_metadata || jsonb_build_object(
    cast(:metadata_key as text), coalesce(review_metadata -> cast(:metadata_key as text), '{}'::jsonb)
        || jsonb_build_object(cast(:event_id as text), cast(:classification as jsonb)))
WHERE id = cast(:review_row_id as uuid) AND tenant_id = cast(:tenant_id as uuid)
  AND (review_metadata -> cast(:metadata_key as text) -> cast(:event_id as text)) IS NULL
RETURNING id
""")


def _binding(draft: FindingDecisionDraft) -> dict[str, object]:
    c = draft.candidate
    return {
        "tenant_id": c.tenant_id,
        "review_row_id": c.review_row_id,
        "document_id": c.document_id,
        "document_revision_id": c.document_revision_id,
        "artifact_id": c.artifact_id,
        "artifact_version": c.artifact_version,
        "artifact_hash": c.artifact_hash,
        "generation": c.generation,
        "fencing_token": c.fencing_token,
        "thread_id": c.thread_id,
        "checkpoint_id": c.checkpoint_id,
        "finding_id": draft.finding_id,
        "finding_kind": draft.finding_kind.value,
        "action": draft.action.value,
        "reviewer_id": draft.reviewer_id,
        "reason": draft.reason,
        "proposed_text": draft.proposed_text,
        "expected_ledger_revision": draft.expected_ledger_revision,
    }


class FindingDecisionLedgerWriter:
    """Append provisional reviewer intent inside caller-owned transaction.

    DB RLS and the INSERT guard revalidate the exact pending candidate; no
    APPROVED/TRUSTED state transitions happen in this adapter.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        tenant_id: UUID,
        authenticated_reviewer_id: str,
        source_item_id: str,
        ordinal: int,
        idempotency_key: str,
        draft: FindingDecisionDraft,
    ) -> FindingDecisionWriteReceipt:
        c = draft.candidate
        if (
            tenant_id != c.tenant_id
            or authenticated_reviewer_id != draft.reviewer_id
            or not authenticated_reviewer_id.strip()
            or not source_item_id.strip()
            or ordinal < 0
            or len(idempotency_key.strip()) < 8
        ):
            raise FindingDecisionIdentityError("tenant, reviewer or source identity mismatch")
        actual_fingerprint = stable_finding_id(
            c, draft.finding_kind, source_item_id=source_item_id, ordinal=ordinal
        )
        if draft.finding_id != actual_fingerprint:
            raise FindingDecisionIdentityError("finding fingerprint mismatch")
        if draft.finding_kind is not FindingDecisionKind.RISK:
            raise FindingDecisionIdentityError(
                "critique observations require their own typed persisted evidence envelope"
            )

        keys = {
            "tenant_id": tenant_id,
            "review_row_id": c.review_row_id,
            "idempotency_key": idempotency_key,
        }
        locked = (await self._session.execute(_LOCK, keys)).mappings().first()
        if locked is None or locked.get("project_id") is None:
            raise FindingDecisionIdentityError("missing active tenant-scoped review row")
        metadata = locked.get("review_metadata") or {}
        bound = metadata.get("candidate_binding") or {}
        if (
            metadata.get("trust_candidate_required") is not True
            or locked.get("document_id") != c.document_id
            or locked.get("thread_id") != c.thread_id
            or locked.get("checkpoint_id") != c.checkpoint_id
            or locked.get("lineage_generation") != c.generation
            or locked.get("lineage_fencing_token") != c.fencing_token
            or bound.get("artifact_id") != str(c.artifact_id)
            or bound.get("document_id") != str(c.document_id)
            or str(bound.get("artifact_version")) != str(c.artifact_version)
            or bound.get("artifact_hash") != c.artifact_hash
        ):
            raise FindingDecisionIdentityError("pending review was rebound or superseded")

        # Validate actual membership in the exact proposed payload under the
        # SAME RLS-protected transaction. Joining the authority enforces a live
        # generation/fence without locking it after the review row (#758).
        candidate_row = (
            await self._session.execute(
                _CANDIDATE_SOURCE,
                {
                    "artifact_id": c.artifact_id,
                    "tenant_id": tenant_id,
                    "project_id": locked["project_id"],
                    "document_id": c.document_id,
                    "revision_id": c.document_revision_id,
                    "artifact_version": c.artifact_version,
                    "artifact_hash": c.artifact_hash,
                    "generation": c.generation,
                    "fencing_token": c.fencing_token,
                },
            )
        ).mappings().first()
        payload = candidate_row.get("payload") if candidate_row is not None else None
        if not isinstance(payload, Mapping) or artifact_digest(payload) != c.artifact_hash:
            raise FindingDecisionIdentityError(
                "exact current proposed candidate payload is missing or changed"
            )
        try:
            verify_risk_source_membership(
                payload, source_item_id=source_item_id, ordinal=ordinal
            )
        except FindingSourceNotBound as exc:
            raise FindingDecisionIdentityError(
                "requested finding is not a member of the exact candidate"
            ) from exc

        binding = {
            **_binding(draft),
            "source_item_id": source_item_id,
            "source_ordinal": ordinal,
        }
        classifications = metadata.get(FINDING_CLASSIFICATION_KEY, {})
        if not isinstance(classifications, dict):
            raise FindingDecisionIdentityError("invalid review decision classification")
        classification = draft.classification.model_dump(mode="json") if draft.classification else None
        existing = (await self._session.execute(_REPLAY, keys)).mappings().first()
        if existing is not None:
            if (
                any(existing.get(name) != value for name, value in binding.items())
                or classifications.get(str(existing["event_id"])) != classification
            ):
                raise FindingDecisionIdempotencyConflict("replay key has different contents")
            return FindingDecisionWriteReceipt(
                event_id=existing["event_id"],
                ledger_revision=int(existing["ledger_revision"]),
                replayed=True,
            )

        current = (await self._session.execute(_CURRENT, keys)).mappings().first()
        last_revision = int(current["ledger_revision"]) if current else 0
        if last_revision != draft.expected_ledger_revision:
            raise FindingDecisionRevisionConflict("stale ledger revision")

        from uuid import uuid4

        record = {
            **binding,
            **keys,
            "project_id": locked["project_id"],
            "source_item_id": source_item_id,
            "source_ordinal": ordinal,
            "created_by": authenticated_reviewer_id,
            "event_id": uuid4(),
            "ledger_revision": last_revision + 1,
        }
        result = (await self._session.execute(_APPEND, record)).mappings().first()
        if result is None:
            raise FindingDecisionRevisionConflict("ledger event not returned")
        if classification is not None:
            saved = (await self._session.execute(_APPEND_CLASSIFICATION, {
                "metadata_key": FINDING_CLASSIFICATION_KEY,
                "tenant_id": tenant_id,
                "review_row_id": c.review_row_id,
                "event_id": str(result["event_id"]),
                "classification": json.dumps(classification),
            })).mappings().first()
            if saved is None or saved["id"] != c.review_row_id:
                raise FindingDecisionRevisionConflict("classification not recorded with event")
        return FindingDecisionWriteReceipt(
            event_id=result["event_id"],
            ledger_revision=int(result["ledger_revision"]),
            replayed=False,
        )
