"""TS-UD-HEALTH-018-002 - Deterministic risk health scorer.

Formula v0:
- no completed assessment, or extraction quality below 0.40, returns honest-null.
- successful clean assessment scores 90 with explicit clean-assessment evidence.
- otherwise score = max(0, 95 - severity penalties), where LOW=5,
  MEDIUM=12, HIGH=25, CRITICAL=40.
"""

from __future__ import annotations

from src.evidence.domain.runtime_trust import EvidenceRef, EvidenceTier
from src.health.domain.health_vector import (
    HealthBand,
    HealthDimension,
    HealthNullReason,
    HealthSignal,
    band_for_score,
)
from src.project_state.domain.coverage import RiskCoverage, describe_coverage
from src.project_state.domain.entities import ProjectRisk

_QUALITY_FLOOR = 0.4
_DEFAULT_CONFIDENCE = 0.7
_UNASSESSED_CRITIQUE_CONFIDENCE_CAP = 0.3
_CLEAN_ASSESSMENT_SCORE = 90.0
_SEVERITY_WEIGHTS = {
    "LOW": 5.0,
    "MEDIUM": 12.0,
    "HIGH": 25.0,
    "CRITICAL": 40.0,
}


def score_risk_dimension(
    risks: list[ProjectRisk],
    *,
    assessment_ran: bool,
    extraction_quality: float | None = None,
    withheld_risks: int = 0,
    critique_assessed: bool = True,
    coverage: RiskCoverage | None = None,
) -> HealthSignal:
    """Score project risk health without treating missing assessment as green.

    ``coverage`` (verified-subset projection, JV1): ``risks`` are then only the
    verified, anchored subset. Excluded proposals are never read as absent
    risk: zero verified risks is ``insufficient`` coverage (null score), and a
    partial set is scored with an explicit ``missing_data`` note and a
    confidence scaled by the verified share.
    """

    confidence = _confidence_from_quality(extraction_quality)
    if not assessment_ran:
        return _unknown_signal(
            confidence=0.0,
            missing_data=["risk assessment did not run"],
        )
    if extraction_quality is not None and extraction_quality < _QUALITY_FLOOR:
        return _unknown_signal(
            confidence=confidence,
            missing_data=["poor extraction quality"],
        )
    if coverage is not None:
        if coverage.included == 0 or not risks:
            return _unknown_signal(
                confidence=confidence, missing_data=[describe_coverage(coverage)]
            )
        if coverage.excluded > 0:
            penalty = sum(_risk_penalty(risk) for risk in risks)
            score = max(0.0, 95.0 - penalty)
            share = coverage.included / max(coverage.extracted, coverage.included)
            return _qualify(HealthSignal(
                dimension=HealthDimension.RISK,
                score=score,
                band=band_for_score(score),
                confidence=round(confidence * share, 4),
                evidence=_risk_evidence(risks),
                missing_data=[describe_coverage(coverage)],
            ), critique_assessed)
        withheld_risks = 0
    if not risks and withheld_risks > 0:
        # Proposals existed but none is source-verified: absence of trusted risks is
        # NOT a clean assessment.
        return _unknown_signal(
            confidence=confidence,
            missing_data=[f"{withheld_risks} risk proposal(s) withheld: evidence not verified"],
        )
    if not risks and not critique_assessed:
        # A zero-risk *clean* assessment requires completed critique (N12).
        # Keep established risks scored in other branches; an unfinished
        # critique cannot manufacture VERIFIED clean evidence.
        return _unknown_signal(
            confidence=min(confidence, _UNASSESSED_CRITIQUE_CONFIDENCE_CAP),
            missing_data=["critique not assessed", "clean risk assessment not established"],
        )
    if not risks:
        score = _CLEAN_ASSESSMENT_SCORE
        return _qualify(HealthSignal(
            dimension=HealthDimension.RISK,
            score=score,
            band=band_for_score(score),
            confidence=confidence,
            evidence=[
                EvidenceRef(
                    ref_id="risk-assessment-clean",
                    source="risk_assessment",
                    tier=EvidenceTier.VERIFIED,
                    locator="assessment",
                )
            ],
        ), critique_assessed)

    penalty = sum(_risk_penalty(risk) for risk in risks)
    score = max(0.0, 95.0 - penalty)
    return _qualify(HealthSignal(
        dimension=HealthDimension.RISK,
        score=score,
        band=band_for_score(score),
        confidence=confidence,
        evidence=_risk_evidence(risks),
        missing_data=(
            [f"{withheld_risks} risk proposal(s) withheld: evidence not verified"]
            if withheld_risks > 0 else []
        ),
    ), critique_assessed)


def _qualify(signal: HealthSignal, critique_assessed: bool) -> HealthSignal:
    """Critique (N12) not assessed: keep the number but flag it and cap its confidence."""
    if critique_assessed:
        return signal
    return signal.model_copy(update={
        "confidence": min(signal.confidence, _UNASSESSED_CRITIQUE_CONFIDENCE_CAP),
        "missing_data": [*signal.missing_data, "critique not assessed"],
    })


def _unknown_signal(*, confidence: float, missing_data: list[str]) -> HealthSignal:
    return HealthSignal(
        dimension=HealthDimension.RISK,
        score=None,
        band=HealthBand.UNKNOWN,
        confidence=confidence,
        missing_data=missing_data,
        null_reason=HealthNullReason.INSUFFICIENT_EVIDENCE,
    )


def _confidence_from_quality(extraction_quality: float | None) -> float:
    if extraction_quality is None:
        return _DEFAULT_CONFIDENCE
    return min(1.0, max(0.0, extraction_quality))


def _risk_penalty(risk: ProjectRisk) -> float:
    severity = risk.payload.severity or risk.payload.impact
    if severity is None:
        return _SEVERITY_WEIGHTS["MEDIUM"]
    return _SEVERITY_WEIGHTS.get(str(severity.value).upper(), _SEVERITY_WEIGHTS["MEDIUM"])


def _risk_evidence(risks: list[ProjectRisk]) -> list[EvidenceRef]:
    evidence: list[EvidenceRef] = []
    for risk in risks:
        if risk.evidence:
            evidence.extend(risk.evidence)
        else:
            evidence.append(
                EvidenceRef(
                    ref_id=str(risk.entity_id),
                    source="risk_assessment",
                    tier=EvidenceTier.WEAK,
                    locator=str(risk.entity_id),
                )
            )
    return evidence


__all__ = ["score_risk_dimension"]
