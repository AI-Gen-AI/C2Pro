"""Idempotent bootstrap of canonical ProjectState from trusted source evidence.

The caller owns the transaction; this service NEVER commits or approves HITL.
It will NOT update or replace existing canonical state without an explicit
revision reconciliation plan. Fails closed rather than silently overwriting.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from src.core.tenants.types import require_tenant_id
from src.project_state.application.trusted_artifact_projector import (
    TrustedRevisionBundle,
    TrustedStateCandidate,
    build_trusted_state_candidate,
)
from src.project_state.domain.aggregate import ProjectState
from src.project_state.domain.coverage import RiskCoverage
from src.project_state.ports.project_state_repository import ProjectStateRepository

MaterializationStatus = Literal[
    "no_trusted_artifacts",
    "source_provenance_unavailable",
    "created",
    "unchanged",
    "reconciliation_required",
    "selective_projection_read_only",
]


@dataclass(frozen=True)
class MaterializationOutcome:
    status: MaterializationStatus
    clause_count: int
    risk_count: int
    trusted_revisions: int
    rejected_unverified_risks: int
    # Verified-subset coverage (None only for outcomes that built no candidate).
    coverage: RiskCoverage | None = None
    # Why a block is terminal (``source_provenance_unavailable`` only).
    block_reason: str | None = None
    # Operational counts behind a block (no text): used as its evidence fingerprint.
    source_evidence: dict[str, int] | None = None


def _source_guard(
    candidate: TrustedStateCandidate, bundles: Sequence[TrustedRevisionBundle],
) -> MaterializationOutcome | None:
    """Block only genuinely unusable SOURCES (physical clauses), never risks.

    Founder decision (JV1): unverified / unanchored risks no longer block the
    canonical state. They are excluded with a reason and surfaced through
    ``candidate.coverage``; Health scores the verified subset only and reports
    ``insufficient`` coverage when no risk is verified, so an empty verified
    set is never read as a clean assessment. The anchoring rule for the risks
    that ARE included is unchanged (see the projector).
    """
    diagnostics = candidate.diagnostics
    reason: str | None = None
    if diagnostics.revision_bound_clauses == 0:
        reason = "no_revision_bound_clauses"
    elif diagnostics.missing_clause_source_revisions != 0:
        reason = "missing_clause_source_revision"
    elif any(not bundle.source_clauses for bundle in bundles):
        reason = "bundle_without_physical_clauses"
    if reason is None:
        return None
    return MaterializationOutcome(
        "source_provenance_unavailable",
        0,
        0,
        diagnostics.input_bundles,
        diagnostics.rejected_unverified_risks,
        coverage=candidate.coverage,
        block_reason=reason,
        source_evidence={
            "input_bundles": diagnostics.input_bundles,
            "bound_clauses": diagnostics.revision_bound_clauses,
            "missing_clause_revisions": diagnostics.missing_clause_source_revisions,
            "bundles_without_clauses": sum(1 for b in bundles if not b.source_clauses),
        },
    )


def read_selective_trusted_state(
    *, project_id: UUID, tenant_id: UUID, bundles: Sequence[TrustedRevisionBundle],
) -> tuple[MaterializationOutcome, ProjectState | None]:
    """ADR-034: score the current trusted projection without editing ProjectState.

    The caller must use the authoritative TRUSTED+ACTIVE repository. The
    physical-source guard is identical to canonical materialization.
    """
    candidate = build_trusted_state_candidate(
        project_id=project_id, tenant_id=tenant_id, bundles=bundles,
    )
    if candidate is None:
        return MaterializationOutcome("no_trusted_artifacts", 0, 0, 0, 0), None
    blocked = _source_guard(candidate, bundles)
    if blocked is not None:
        return blocked, None
    state = candidate.state
    return MaterializationOutcome(
        "selective_projection_read_only", len(state.clauses), len(state.risks),
        candidate.diagnostics.input_bundles, candidate.diagnostics.rejected_unverified_risks,
        coverage=candidate.coverage,
    ), state


async def materialize_trusted_state_if_absent(
    *,
    project_id: UUID,
    tenant_id: UUID,
    bundles: Sequence[TrustedRevisionBundle],
    repository: ProjectStateRepository,
) -> MaterializationOutcome:
    """Bootstrap only. Existing state is read, not overwritten.

    This is intentionally NOT called by an HTTP endpoint. Source bundles must
    have been obtained from the trusted-current repository inside the existing
    tenant-bound transaction; a boolean trust marker alone grants no authority.
    """
    candidate = build_trusted_state_candidate(
        project_id=project_id,
        tenant_id=tenant_id,
        bundles=bundles,
    )
    if candidate is None:
        return MaterializationOutcome("no_trusted_artifacts", 0, 0, 0, 0)
    diagnostics = candidate.diagnostics
    blocked = _source_guard(candidate, bundles)
    if blocked is not None:
        return blocked

    state = candidate.state
    insert_if_absent = getattr(repository, "insert_if_absent", None)
    if not callable(insert_if_absent):
        raise RuntimeError("TRUSTED_STATE_ATOMIC_INSERT_REQUIRED")
    # Never race between get() and destructive save(): the DB PK arbitrates.
    # Never call ProjectStateRepository.save() during bootstrap.
    created = await insert_if_absent(state)
    if created:
        return MaterializationOutcome(
            "created",
            len(state.clauses),
            len(state.risks),
            diagnostics.input_bundles,
            diagnostics.rejected_unverified_risks,
            coverage=candidate.coverage,
        )

    existing = await repository.get(project_id, require_tenant_id(tenant_id))
    if existing is None:
        # Example: conflicting row exists for a different tenant under RLS.
        raise RuntimeError("TRUSTED_STATE_ATOMIC_CONFLICT_NOT_VISIBLE")
    ignore = {"risk_coverage"}
    if existing.model_dump(mode="json", exclude=ignore) == state.model_dump(
        mode="json", exclude=ignore
    ):
        # Same entities. A state persisted before coverage was bound (or with a
        # stale binding) is healed from the candidate computed for these exact
        # entities; never from anything older.
        if existing.risk_coverage != state.risk_coverage:
            set_coverage = getattr(repository, "set_risk_coverage", None)
            if callable(set_coverage) and state.risk_coverage is not None:
                await set_coverage(project_id, require_tenant_id(tenant_id), state.risk_coverage)
        return MaterializationOutcome(
            "unchanged",
            len(state.clauses),
            len(state.risks),
            diagnostics.input_bundles,
            diagnostics.rejected_unverified_risks,
            coverage=candidate.coverage,
        )
    # Different trusted set OR manual edits require an explicit,
    # revision-aware reconciliation. Do not overwrite existing state.
    return MaterializationOutcome(
        "reconciliation_required",
        len(state.clauses),
        len(state.risks),
        diagnostics.input_bundles,
        diagnostics.rejected_unverified_risks,
        coverage=candidate.coverage,
    )


__all__ = [
    "MaterializationOutcome",
    "MaterializationStatus",
    "materialize_trusted_state_if_absent",
    "read_selective_trusted_state",
]
