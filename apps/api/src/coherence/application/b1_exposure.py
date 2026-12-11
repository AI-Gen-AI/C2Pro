"""JV1 B1 contract-only Project Exposure Index (ADR-034 Enmienda 1 + Enmienda 2 note).

Validated = findings in the TRUSTED selective projection (human-confirmed plus
``system:c2pro-auto-accept``). Projected = validated plus findings still pending a
decision, as if approved. Dismissed findings and coverage notices never count.
A dimension with no evaluated (mapped) finding stays unknown (null).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.analysis.domain.selective_review import (
    CANDIDATE,
    KEY,
    PROJECTION,
    SCHEMA,
    alert_id,
    global_coverage_status,
    marker,
    proposed_severity,
    risk_hash,
    section_coverage_fields,
)
from src.analysis.domain.trust import TrustState, artifact_digest
from src.coherence.application.validated_findings_evidence import (
    DIMENSIONS,
    ExposureBands,
    ExposureFact,
)

# Explicit EPC control -> dimension table. It is the B1 oracle taxonomy (section 6.2) already
# enforced by N4 (``EPC_CONTROL_DIMENSIONS``); re-exported here so the exposure index and the
# documented table in ADR-034 Enmienda 2 cannot drift apart (a test pins the 20 entries).
EPC_DIMENSION: Mapping[str, str] = EPC_CONTROL_DIMENSIONS
_CATEGORY_ALIASES = {"SCHEDULE": "TIME", "FINANCIAL": "BUDGET"}
MEMBER_B1 = "b1_selective"


def b1_bands() -> ExposureBands:
    raw = yaml.safe_load(Path(__file__).with_name("exposure_bands_b1.yaml").read_text())
    return ExposureBands(**raw)


def dimension_of(risk: Mapping[str, Any]) -> str | None:
    """Control table first; the finding's own category only when it has no known control."""
    control = risk.get("epc_control_id")
    if isinstance(control, str) and control in EPC_DIMENSION:
        return EPC_DIMENSION[control]
    category = str(risk.get("category") or "").upper()
    category = _CATEGORY_ALIASES.get(category, category)
    return category if category in DIMENSIONS else None


def severity_of(risk: Mapping[str, Any]) -> str | None:
    return proposed_severity({"severity_proposed": risk.get("severity") or risk.get("severity_proposed")})


def _fact(artifact: UUID, revision: UUID, finding: str, risk: Mapping[str, Any], state: str) -> ExposureFact | None:
    dimension, severity = dimension_of(risk), severity_of(risk)
    if dimension is None or severity is None or risk.get("finding_type") == "COBERTURA":
        return None
    return ExposureFact(
        canonical_key=f"{revision}:{finding}", dimension=dimension, severity=severity,
        state=state, evidence_id=f"{artifact}:{finding}",
    )


@dataclass(frozen=True)
class B1Inputs:
    facts: list[ExposureFact] = field(default_factory=list)
    unscored_pending: int = 0
    coverage_incomplete: bool | None = None
    unexamined_pages: int | None = None


def coverage_of(candidates: Sequence[tuple[UUID, UUID, Mapping[str, Any]]]) -> tuple[bool | None, int | None]:
    """(incomplete?, NOT_EXAMINED page count) over the current selective candidates; None = unknown."""
    if not candidates:
        return None, None
    incomplete, pages = False, 0
    for _, _, payload in candidates:
        diagnostic = payload.get("n4_review_diagnostics")
        if global_coverage_status(diagnostic) in ("COMPLETE_WITH_GAPS", "UNKNOWN"):
            incomplete = True
        for row in section_coverage_fields(diagnostic):
            if row.get("status") == "NOT_EXAMINED":
                pages += int(row["page_end"]) - int(row["page_start"]) + 1
    return incomplete, (pages if incomplete and pages else None)


def b1_inputs(
    *, tenant: UUID,
    projections: Sequence[tuple[UUID, UUID, Mapping[str, Any]]],
    candidates: Sequence[tuple[UUID, UUID, Mapping[str, Any]]],
    decisions: Mapping[UUID, Mapping[str, Any] | None],
) -> B1Inputs:
    """Pure: (artifact_id, revision_id, payload) triples plus per-alert decisions -> exposure inputs."""
    facts: list[ExposureFact] = []
    unscored = 0
    projected: dict[UUID, set[str]] = {}
    for artifact, revision, payload in projections:
        entries = (marker(payload) or {}).get("confirmations", [])
        risks = payload.get("extracted_risks")
        if not isinstance(risks, list) or len(risks) != len(entries):
            continue  # a malformed projection grants nothing
        for entry, risk in zip(entries, risks, strict=True):
            finding = str(entry.get("finding_hash"))
            projected.setdefault(revision, set()).add(finding)
            if (fact := _fact(artifact, revision, finding, risk, "CONFIRMED")) is not None:
                facts.append(fact)
    for artifact, revision, payload in candidates:
        for risk in payload.get("extracted_risks", []):
            finding = risk_hash(risk)
            decision = decisions.get(alert_id(tenant, revision, finding)) or {}
            if finding in projected.get(revision, set()) or decision.get("action") == "DISMISSED":
                continue
            if severity_of(risk) is None and risk.get("finding_type") != "COBERTURA":
                unscored += 1  # pending, but cannot be weighed: surfaced, never silently dropped
            elif (fact := _fact(artifact, revision, finding, risk, "PENDING")) is not None:
                facts.append(fact)
    incomplete, pages = coverage_of(candidates)
    return B1Inputs(facts, unscored, incomplete, pages)


def b1_facts(
    *, tenant: UUID,
    projections: Sequence[tuple[UUID, UUID, Mapping[str, Any]]],
    candidates: Sequence[tuple[UUID, UUID, Mapping[str, Any]]],
    decisions: Mapping[UUID, Mapping[str, Any] | None],
) -> list[ExposureFact]:
    return b1_inputs(tenant=tenant, projections=projections, candidates=candidates, decisions=decisions).facts


async def load_b1_inputs(db: AsyncSession, project: UUID, tenant: UUID) -> B1Inputs:
    from src.temporal.adapters.persistence.models import DocumentRevisionORM

    rows = (await db.scalars(
        select(DocumentArtifactORM).join(
            DocumentRevisionORM, DocumentRevisionORM.revision_id == DocumentArtifactORM.document_revision_id,
        ).where(
            DocumentArtifactORM.tenant_id == tenant, DocumentArtifactORM.project_id == project,
            DocumentArtifactORM.lifecycle_status == "active",
            DocumentArtifactORM.trust_state.in_([TrustState.TRUSTED.value, TrustState.PROPOSED.value]),
            DocumentArtifactORM.payload[KEY]["schema"].astext == SCHEMA,
            DocumentRevisionORM.tenant_id == tenant, DocumentRevisionORM.project_id == project,
            DocumentRevisionORM.document_id == DocumentArtifactORM.document_id,
            DocumentRevisionORM.valid_to.is_(None),
        )
    )).all()
    projections: list[tuple[UUID, UUID, Mapping[str, Any]]] = []
    candidates: list[tuple[UUID, UUID, Mapping[str, Any]]] = []
    for row in rows:
        kind = (marker(row.payload) or {}).get("kind")
        if row.document_revision_id is None or artifact_digest(row.payload) != row.artifact_hash:
            continue
        if row.trust_state == TrustState.TRUSTED.value and kind == PROJECTION:
            projections.append((row.artifact_id, row.document_revision_id, row.payload))
        elif row.trust_state == TrustState.PROPOSED.value and kind == CANDIDATE:
            candidates.append((row.artifact_id, row.document_revision_id, row.payload))
    ids = [
        alert_id(tenant, revision, risk_hash(risk))
        for _, revision, payload in candidates for risk in payload.get("extracted_risks", [])
    ]
    decisions: dict[UUID, Mapping[str, Any] | None] = {}
    if ids:
        for alert in (await db.scalars(select(Alert).where(
            Alert.tenant_id == tenant, Alert.project_id == project, Alert.id.in_(ids),
        ))).all():
            decisions[alert.id] = (marker(alert.alert_metadata or {}) or {}).get("decision")
    return b1_inputs(tenant=tenant, projections=projections, candidates=candidates, decisions=decisions)
