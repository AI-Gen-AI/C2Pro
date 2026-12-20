"""Strict schema for ``system_recovery.trusted_projection_index.projection_detail``.

system_recovery has NO RLS, so the column may carry operational facts only:
closed-enum codes, non-negative counts, UUID strings, fixed-length hex
fingerprints, ISO-8601 timestamps and bounded lists. There is no free-text
field anywhere and unknown keys (nested ones included) are rejected.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

_UUID = Annotated[
    str,
    StringConstraints(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
        min_length=36,
        max_length=36,
    ),
]
_HEX64 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
_Count = Annotated[int, Field(ge=0, le=1_000_000, strict=True)]

BlockCode = Literal[
    "no_revision_bound_clauses",
    "missing_clause_source_revision",
    "bundle_without_physical_clauses",
    "reconciliation_required",
    "source_provenance_unavailable",
]
OutcomeStatus = Literal["source_provenance_unavailable", "reconciliation_required"]
ExclusionCode = Literal["unverified_quote", "no_anchor", "ambiguous_anchor"]
CoverageStatusCode = Literal["complete", "partial", "insufficient", "unknown"]
ProjectionStateCode = Literal["pending", "projected", "obsolete", "blocked"]
MAX_IDS = 100

_STRICT = ConfigDict(extra="forbid", frozen=True)


def _iso(value: str) -> str:
    if len(value) > 40:
        raise ValueError("timestamp too long")
    datetime.fromisoformat(value)
    return value


class SourceEvidence(BaseModel):
    model_config = _STRICT

    input_bundles: _Count = 0
    bound_clauses: _Count = 0
    missing_clause_revisions: _Count = 0
    bundles_without_clauses: _Count = 0


class Reevaluation(BaseModel):
    model_config = _STRICT

    requested_at: str
    previous_state: ProjectionStateCode
    previous_attempts: _Count
    previous_reason: BlockCode | None = None
    artifact_fp: _HEX64
    evidence_fp_at_reopen: _HEX64 | None = None
    force: bool = False

    _ts = field_validator("requested_at")(_iso)


class ProjectionDetail(BaseModel):
    model_config = _STRICT

    reason: BlockCode | None = None
    status: OutcomeStatus | None = None
    coverage_status: CoverageStatusCode | None = None
    extracted: _Count | None = None
    included: _Count | None = None
    excluded: _Count | None = None
    excluded_by_reason: dict[ExclusionCode, _Count] = Field(default_factory=dict)
    artifact_ids: list[_UUID] = Field(default_factory=list, max_length=MAX_IDS)
    revision_ids: list[_UUID] = Field(default_factory=list, max_length=MAX_IDS)
    evidence: SourceEvidence | None = None
    evidence_fp: _HEX64 | None = None
    blocked_at: str | None = None
    reevaluation: Reevaluation | None = None

    _ts = field_validator("blocked_at")(lambda v: v if v is None else _iso(v))


PROJECTION_DETAIL_ALLOWED_KEYS = frozenset(ProjectionDetail.model_fields)
REEVALUATION_ALLOWED_KEYS = frozenset(Reevaluation.model_fields)


def validate_projection_detail(detail: dict[str, Any]) -> None:
    """Raise ``ValueError`` unless ``detail`` fits the strict operational schema."""
    ProjectionDetail.model_validate(detail)


__all__ = [
    "PROJECTION_DETAIL_ALLOWED_KEYS",
    "REEVALUATION_ALLOWED_KEYS",
    "ProjectionDetail",
    "validate_projection_detail",
]
