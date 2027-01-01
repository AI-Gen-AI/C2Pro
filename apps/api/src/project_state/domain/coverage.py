"""Risk-evidence coverage of a canonical ProjectState (founder decision, JV1).

A contract may carry some risks that are verified and anchored to one physical
clause and others that are not. Only the verified, anchored subset becomes a
canonical risk. The remainder is NOT dropped silently and NEVER counts as
"no risk": it is carried here as ``pending verification`` with an explicit
reason, so Health can say how much of the assessment it stands on.

Pure value objects. Nothing here verifies anything or relaxes the anchoring
rule; it only records what the projector already decided.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ExclusionReason = Literal["unverified_quote", "ambiguous_anchor", "no_anchor"]
CoverageStatus = Literal["complete", "partial", "insufficient", "unknown"]

_FROZEN = ConfigDict(extra="forbid", frozen=True)
_TITLE_LIMIT = 200


class ExcludedRisk(BaseModel):
    """A risk proposal kept out of the canonical state, pending verification."""

    model_config = _FROZEN

    reason: ExclusionReason
    document_id: UUID
    revision_id: UUID
    title: str
    clause_ref: str | None = None


class RiskCoverage(BaseModel):
    """How much of the extracted risk set the canonical state stands on.

    ``complete``     every extracted risk is verified and anchored (and >= 1).
    ``partial``      some verified risks are scored; the rest are excluded.
    ``insufficient`` no verified risk: Health must not claim "no risk".
    ``unknown``      no coverage bound to the state being scored (missing or
                     stale): Health must not claim anything about risk.

    ``state_fingerprint`` binds the coverage to the exact canonical state it
    was computed for (project, tenant, revisions, clause and risk entities).
    """

    model_config = _FROZEN

    state_fingerprint: str | None = None
    status: CoverageStatus
    extracted: int = Field(ge=0)
    included: int = Field(ge=0)
    excluded: int = Field(ge=0)
    excluded_by_reason: dict[str, int] = Field(default_factory=dict)
    excluded_risks: list[ExcludedRisk] = Field(default_factory=list)

    @property
    def is_partial(self) -> bool:
        return self.status == "partial"


def build_risk_coverage(
    *, included: int, excluded: Sequence[ExcludedRisk]
) -> RiskCoverage:
    excluded_count = len(excluded)
    if included == 0:
        status: CoverageStatus = "insufficient"
    elif excluded_count:
        status = "partial"
    else:
        status = "complete"
    return RiskCoverage(
        status=status,
        extracted=included + excluded_count,
        included=included,
        excluded=excluded_count,
        excluded_by_reason=dict(sorted(Counter(item.reason for item in excluded).items())),
        excluded_risks=[
            item.model_copy(update={"title": item.title[:_TITLE_LIMIT]}) for item in excluded
        ],
    )


def unknown_coverage(state_fingerprint: str | None = None) -> RiskCoverage:
    return RiskCoverage(
        status="unknown", extracted=0, included=0, excluded=0, state_fingerprint=state_fingerprint
    )


def describe_coverage(coverage: RiskCoverage) -> str:
    """Single factual sentence for ``missing_data`` (never implies absence of risk)."""
    reasons = ", ".join(f"{key}={value}" for key, value in coverage.excluded_by_reason.items())
    if coverage.status == "unknown":
        return "risk coverage unknown: no coverage is bound to this canonical state"
    if coverage.status == "insufficient":
        return (
            f"insufficient risk coverage: {coverage.included} of {coverage.extracted} "
            f"risk proposal(s) verified; absence of verified risks is not a clean assessment"
            + (f" (excluded: {reasons})" if reasons else "")
        )
    return (
        f"partial risk coverage: {coverage.included} of {coverage.extracted} risk "
        f"proposal(s) verified and scored; {coverage.excluded} excluded pending "
        f"verification ({reasons})"
    )


__all__ = [
    "CoverageStatus",
    "ExcludedRisk",
    "ExclusionReason",
    "RiskCoverage",
    "build_risk_coverage",
    "describe_coverage",
    "unknown_coverage",
]
