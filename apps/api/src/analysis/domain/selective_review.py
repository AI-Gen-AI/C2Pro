"""ADR-034: exact finding membership, provisional alert data and trusted subsets.

No I/O. The original candidate is immutable; only an explicit human
confirmation can contribute an item to a new trusted projection.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from uuid import UUID, uuid5

from typing_extensions import TypedDict

from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.analysis.domain.trust import CandidateBinding, StaleCandidateError, artifact_digest
from src.modules.hitl.domain.finding_source_membership import risk_source_item_id

KEY = "selective_review"
CANDIDATE = "candidate"
PROJECTION = "trusted_projection"
SCHEMA = "adr034/v1"
REVIEW_MODE = "SELECTIVE_PER_FINDING"
_SEVERITY = {
    "CRITICA": "CRITICAL", "ALTA": "HIGH", "MEDIA": "MEDIUM", "BAJA": "LOW",
    "CRITICAL": "CRITICAL", "HIGH": "HIGH", "MEDIUM": "MEDIUM", "LOW": "LOW",
}
_VERIFIED = {"VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED"}
SelectiveCoverageStatus = Literal["CON_RIESGO", "AUSENTE", "CUBIERTO", "NO_EVALUADO"]
GlobalCoverageStatus = Literal["COMPLETE", "COMPLETE_WITH_GAPS", "UNKNOWN", "LEGACY"]


class SelectiveCoverageRow(TypedDict):
    epc_control_id: str
    status: SelectiveCoverageStatus


_MODEL_COVERAGE: dict[str, SelectiveCoverageStatus] = {
    "CONFORME": "CUBIERTO",
    "CON_RIESGO": "CON_RIESGO",
    "AUSENTE": "AUSENTE",
    "EN_DOCUMENTO_NO_APORTADO": "NO_EVALUADO",
    "NO_APLICA": "NO_EVALUADO",
    "NOT_EXAMINED": "NO_EVALUADO",
}
_PUBLIC_COVERAGE: dict[str, SelectiveCoverageStatus] = {
    "CUBIERTO": "CUBIERTO",
    "CON_RIESGO": "CON_RIESGO",
    "AUSENTE": "AUSENTE",
    "NO_EVALUADO": "NO_EVALUADO",
}

_NAMESPACE = UUID("72e87336-7b6e-4d6d-93b0-f8175c312b0d")


def enabled() -> bool:
    return os.getenv("C2PRO_SELECTIVE_REVIEW") == "1" and os.getenv("C2PRO_N4_ENGINE") == "review_global_v1"


AUTO_ACCEPT_ACTOR = "system:c2pro-auto-accept"
AUTO_C2PRO = "AUTO_C2PRO"
HUMAN = "HUMAN"
AUTO_ACCEPT_LABEL = "incluye hallazgos aceptados por C2Pro"


def auto_accept_enabled() -> bool:
    """ADR-034 Enmienda 1: second explicit flag, default off."""
    return enabled() and os.getenv("C2PRO_AUTO_ACCEPT_NON_GATED") == "1"


def acceptance_source(decision: object) -> str | None:
    """Provenance of a CONFIRMED decision; dismissals and no decision have none."""
    if not isinstance(decision, Mapping) or decision.get("action") != "CONFIRMED":
        return None
    return AUTO_C2PRO if decision.get("actor") == AUTO_ACCEPT_ACTOR else HUMAN


def applies(state: Mapping[str, Any]) -> bool:
    return enabled() and state.get("doc_type") in {"contract", "other"} and bool(state.get("n4_incremental_run_id"))


def marker(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    value = payload.get(KEY)
    if isinstance(value, dict) and value.get("schema") == SCHEMA:
        return value
    return None


def proposed_severity(risk: Mapping[str, Any]) -> str | None:
    value = risk.get("severity_proposed")
    return _SEVERITY.get(value.strip().upper()) if isinstance(value, str) else None


def requires_review(risk: Mapping[str, Any]) -> bool:
    quotes = risk.get("verification_citations")
    # Unknown verification metadata is not permission to bypass review.
    # A legitimate absence can have zero quotes; it is not itself a failed quote.
    return (
        is_coverage_notice(risk)
        or proposed_severity(risk) in {"CRITICAL", None}
        or risk.get("finding_type") == "INCOHERENCIA"
        or not isinstance(quotes, list)
        or any(not isinstance(q, Mapping) or q.get("status") not in _VERIFIED for q in quotes)
        or (not quotes and risk.get("finding_type") != "AUSENCIA")
    )


def risk_hash(risk: Mapping[str, Any]) -> str:
    return risk_source_item_id(risk).removeprefix("risk-sha256:")


def alert_id(tenant_id: UUID, revision_id: UUID, finding_hash: str) -> UUID:
    return uuid5(_NAMESPACE, f"{tenant_id}:{revision_id}:{finding_hash}")


def _coverage_matrix(
    rows: object, *, persisted_public: bool,
) -> list[SelectiveCoverageRow]:
    """One row for every EPC control; ambiguous/missing data is not coverage.

    The raw N4 diagnostic remains unchanged. This is a presentation mapping,
    not a finding count, independent evidence check or trust decision.
    """
    states: dict[str, SelectiveCoverageStatus] = {}
    seen: set[str] = set()
    mapping = _PUBLIC_COVERAGE if persisted_public else _MODEL_COVERAGE
    if isinstance(rows, (list, tuple)):
        for entry in rows:
            if persisted_public:
                if not isinstance(entry, Mapping):
                    continue
                control, status = entry.get("epc_control_id"), entry.get("status")
            else:
                if not isinstance(entry, (list, tuple)) or not entry:
                    continue
                control = entry[0]
                status = entry[1] if len(entry) == 2 else None
            if not isinstance(control, str) or control not in EPC_CONTROL_DIMENSIONS:
                continue
            # Any duplicate makes this control ambiguous, including duplicates
            # with identical values. Other independently reported controls stand.
            states[control] = (
                mapping.get(status, "NO_EVALUADO")
                if control not in seen and isinstance(status, str)
                else "NO_EVALUADO"
            )
            seen.add(control)
    return [
        {"epc_control_id": control, "status": states.get(control, "NO_EVALUADO")}
        for control in sorted(EPC_CONTROL_DIMENSIONS)
    ]


def coverage_fields(diagnostic: object) -> list[SelectiveCoverageRow]:
    """Required B1/F1 coverage from the persisted ReviewGlobalOutput pairs."""
    data = (
        diagnostic.get("diagnostics")
        if isinstance(diagnostic, Mapping) and diagnostic.get("engine") == "review_global_v1"
        else None
    )
    rows = data.get("control_coverage") if isinstance(data, Mapping) else None
    return _coverage_matrix(rows, persisted_public=False)


def published_coverage_fields(rows: object) -> list[SelectiveCoverageRow]:
    """Keep the wire contract complete even on a missing/malformed stored copy."""
    return _coverage_matrix(rows, persisted_public=True)


def coverage_page_count(diagnostic: object) -> int | None:
    """Physical page count pinned by the N4 run, never inferred from its ranges."""
    data = diagnostic.get("diagnostics") if isinstance(diagnostic, Mapping) and diagnostic.get("engine") == "review_global_v1" else None
    count = data.get("page_count") if isinstance(data, Mapping) else None
    return count if type(count) is int and count > 0 else None


def section_coverage_fields(diagnostic: object) -> list[dict[str, Any]]:
    """Page attestation from the exact run, never inferred from findings."""
    data = diagnostic.get("diagnostics") if isinstance(diagnostic, Mapping) and diagnostic.get("engine") == "review_global_v1" else None
    rows = data.get("section_coverage") if isinstance(data, Mapping) else None
    page_count = coverage_page_count(diagnostic)
    if not isinstance(rows, (list, tuple)) or page_count is None:
        return []
    result = []
    previous_end = 0
    for row in rows:
        if not isinstance(row, Mapping):
            return []
        start, end, status = row.get("page_start"), row.get("page_end"), row.get("status")
        if (type(start) is not int or type(end) is not int or start != previous_end + 1
                or end < start or end > page_count or status not in ("EXAMINED", "NOT_EXAMINED")):
            return []
        result.append({"page_start": start, "page_end": end, "status": status})
        previous_end = end
    return result if previous_end == page_count else []


def unexamined_controls(diagnostic: object) -> list[str]:
    data = diagnostic.get("diagnostics") if isinstance(diagnostic, Mapping) and diagnostic.get("engine") == "review_global_v1" else None
    rows = data.get("control_coverage") if isinstance(data, Mapping) else None
    if not isinstance(rows, (list, tuple)):
        return []
    return sorted({row[0] for row in rows if isinstance(row, (list, tuple)) and len(row) == 2
                   and isinstance(row[0], str) and row[0] in EPC_CONTROL_DIMENSIONS
                   and row[1] == "NOT_EXAMINED"})


def global_coverage_status(diagnostic: object) -> GlobalCoverageStatus:
    """Publish the pinned outcome independently of findings; fail closed on bad inventory.

    Historical diagnostics without a page inventory are explicitly LEGACY.
    An explicit incomplete run never becomes legacy, even if details are missing.
    """
    if not isinstance(diagnostic, Mapping) or diagnostic.get("engine") != "review_global_v1":
        return "LEGACY"
    if diagnostic.get("complete") is False:
        return "COMPLETE_WITH_GAPS"
    data = diagnostic.get("diagnostics")
    if not isinstance(data, Mapping):
        return "UNKNOWN"
    if "section_coverage" not in data and "page_count" not in data:
        return "UNKNOWN" if unexamined_controls(diagnostic) else "LEGACY"
    sections = section_coverage_fields(diagnostic)
    if (diagnostic.get("complete") is True and sections
            and all(row["status"] == "EXAMINED" for row in sections)
            and not unexamined_controls(diagnostic)):
        return "COMPLETE"
    return "UNKNOWN"


def is_coverage_notice(risk: Mapping[str, Any]) -> bool:
    return risk.get("finding_type") == "COBERTURA" and isinstance(risk.get("coverage_notice"), dict)


def candidate_items(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Contractual risks plus a separate deterministic coverage review task.

    The task is derived from the immutable candidate's run diagnostic. It is
    never added to extracted_risks, to the WP7 findings count or to TRUSTED.
    """
    risks = list(payload["extracted_risks"])
    diagnostic = payload.get("n4_review_diagnostics")
    status = global_coverage_status(diagnostic)
    if status in ("COMPLETE", "LEGACY"):
        return risks
    inventory = section_coverage_fields(diagnostic)
    sections = [row for row in inventory if row["status"] == "NOT_EXAMINED"]
    controls = unexamined_controls(diagnostic)
    page_labels = [str(row["page_start"]) if row["page_start"] == row["page_end"]
                   else f'{row["page_start"]}-{row["page_end"]}' for row in sections]
    detail = "; ".join([
        *(["Páginas no examinadas: " + ", ".join(page_labels)] if page_labels else []),
        *(["Controles sin conclusión: " + ", ".join(controls)] if controls else []),
        *([] if inventory else ["Inventario de páginas no acreditado"]),
        *([] if sections or controls or not inventory else ["Cobertura global no acreditada"]),
    ])
    risks.append({
        "title": "Cobertura incompleta: revisión manual pendiente",
        "description": detail + ". Reconocer este aviso no examina las páginas ni confirma un riesgo contractual.",
        "finding_type": "COBERTURA",
        "negotiation_ask": "Revisar manualmente las páginas y controles pendientes antes de decidir.",
        "verification_citations": [],
        "coverage_notice": {"status": "NOT_EXAMINED", "sections": sections, "control_ids": controls},
    })
    return risks


def quote_fields(risk: Mapping[str, Any]) -> list[dict[str, Any]]:
    result = []
    for q in risk.get("verification_citations") or []:
        if not isinstance(q, Mapping):
            raise StaleCandidateError("SELECTIVE_QUOTE_METADATA_INVALID")
        status = q.get("status")
        if status not in _VERIFIED and status != "NOT_VERIFIED":
            raise StaleCandidateError("SELECTIVE_QUOTE_STATUS_INVALID")
        verified = status in _VERIFIED
        spans = q.get("original_spans") or []
        page = q.get("actual_page") if verified else None
        first = spans[0] if verified and spans else {}
        if verified and (
            type(page) is not int or page < 1 or not isinstance(first, Mapping)
            or first.get("page") != page
            or type(first.get("start")) is not int or type(first.get("end")) is not int
            or not 0 <= first["start"] < first["end"]
            or not isinstance(spans, list)
            or any(not isinstance(span, Mapping) or type(span.get("page")) is not int
                   or span["page"] < 1 or type(span.get("start")) is not int
                   or type(span.get("end")) is not int or not 0 <= span["start"] < span["end"]
                   for span in spans)
        ):
            raise StaleCandidateError("SELECTIVE_QUOTE_PROVENANCE_INVALID")
        if not verified and (q.get("actual_page") is not None or spans or q.get("analysis_span") is not None):
            raise StaleCandidateError("SELECTIVE_UNVERIFIED_QUOTE_HAS_ANCHOR")
        result.append({
            "text": q.get("text"), "page": page, "status": status, "clause": q.get("clause"),
            "start": first.get("start"), "end": first.get("end"),
            "original_spans": list(spans), "analysis_span": q.get("analysis_span"),
            "ambiguous": bool(q.get("ambiguous")), "occurrences": q.get("occurrences", 0),
        })
    return result


def candidate_binding(row: Any) -> CandidateBinding:
    return CandidateBinding(row.artifact_id, row.document_id, row.artifact_version, row.artifact_hash)


def proposal_metadata(
    *, risk: Mapping[str, Any], binding: CandidateBinding, revision_id: UUID,
    ordinal: int, diagnostic: object,
) -> dict[str, Any]:
    return {
        "document_id": str(binding.document_id), "document_revision_id": str(revision_id),
        "epc_control_id": risk.get("epc_control_id"), "finding_type": risk.get("finding_type"),
        "negotiation_ask": risk.get("negotiation_ask"), "quotes": quote_fields(risk),
        "control_coverage": coverage_fields(diagnostic),
        "finding_hash": risk_hash(risk), "hitl_review_row_id": None,
        **({"coverage_notice": risk["coverage_notice"], "description": risk["description"]}
           if is_coverage_notice(risk) else {}),
        KEY: {
            "schema": SCHEMA, "kind": CANDIDATE, "binding": binding.as_json(),
            "finding_hash": risk_hash(risk), "ordinal": ordinal,
            "requires_review": requires_review(risk), "decision": None,
        },
    }


def confirmed_projection(
    *, candidate: Mapping[str, Any], binding: CandidateBinding,
    previous: Mapping[str, Any] | None, confirmation: Mapping[str, Any],
    previous_binding: Mapping[str, Any] | None,
) -> DocumentArtifact:
    """Rebuild a cumulative projection adding exactly one confirmation."""
    return projection_from_changes(
        candidate=candidate, binding=binding, previous=previous,
        previous_binding=previous_binding, add=[confirmation], remove=[],
    )


def projection_from_changes(
    *, candidate: Mapping[str, Any], binding: CandidateBinding,
    previous: Mapping[str, Any] | None, previous_binding: Mapping[str, Any] | None,
    add: Sequence[Mapping[str, Any]], remove: Sequence[Mapping[str, Any]],
) -> DocumentArtifact:
    """Rebuild a cumulative projection from the original immutable candidate.

    No pending/dismissed risk or candidate-level score, coverage, critique,
    decision package, WBS or other proposed observations enter this projection.
    The preceding version stays immutable; its exact binding is recorded.

    ``add`` are CONFIRMED entries (human or ``system:c2pro-auto-accept``, one
    projection advance for a whole batch). ``remove`` are human DISMISSED
    overrides of an already projected finding: a new superseding version is
    built without that hash and the removal stays auditable in ``removals``.
    """
    if artifact_digest(dict(candidate)) != binding.artifact_hash:
        raise StaleCandidateError("SELECTIVE_CANDIDATE_HASH_MISMATCH")
    identity = marker(candidate)
    if identity is None or identity.get("kind") != CANDIDATE:
        raise StaleCandidateError("SELECTIVE_CANDIDATE_REQUIRED")
    risks = candidate.get("extracted_risks")
    if not isinstance(risks, list):
        raise StaleCandidateError("SELECTIVE_CANDIDATE_RISKS_MISSING")
    by_hash = {risk_hash(r): r for r in risks}
    if len(by_hash) != len(risks):
        raise StaleCandidateError("SELECTIVE_DUPLICATE_FINDING")
    prior = marker(previous) if previous is not None else None
    entries: list[dict[str, Any]] = []
    removals: list[dict[str, Any]] = []
    if prior and prior.get("kind") == PROJECTION and prior.get("binding") == binding.as_json():
        entries = [dict(entry) for entry in prior.get("confirmations", [])]
        removals = [dict(entry) for entry in prior.get("removals", [])]
    for confirmation in add:
        entry = dict(confirmation)
        finding_hash = entry.get("finding_hash")
        if (
            entry.get("action") != "CONFIRMED" or not isinstance(finding_hash, str) or finding_hash not in by_hash
            or not entry.get("actor") or not entry.get("at") or not entry.get("event_id")
            or entry.get("candidate_hash") != binding.artifact_hash
        ):
            raise StaleCandidateError("SELECTIVE_CONFIRMATION_INVALID")
        if any(item.get("finding_hash") == finding_hash for item in entries):
            raise StaleCandidateError("SELECTIVE_ALREADY_COMMITTED")
        entries.append(entry)
    for dismissal in remove:
        entry = dict(dismissal)
        finding_hash = entry.get("finding_hash")
        if (
            entry.get("action") != "DISMISSED" or not isinstance(finding_hash, str)
            or not entry.get("actor") or not entry.get("at") or not entry.get("event_id")
            or not str(entry.get("reason") or "").strip()
            or entry.get("candidate_hash") != binding.artifact_hash
        ):
            raise StaleCandidateError("SELECTIVE_REMOVAL_INVALID")
        if not any(item.get("finding_hash") == finding_hash for item in entries):
            raise StaleCandidateError("SELECTIVE_REMOVAL_NOT_PROJECTED")
        entries = [item for item in entries if item.get("finding_hash") != finding_hash]
        removals.append(entry)
    confirmed = []
    for item in entries:
        raw = by_hash.get(str(item.get("finding_hash")))
        if raw is None or item.get("action") != "CONFIRMED" or item.get("candidate_hash") != binding.artifact_hash:
            raise StaleCandidateError("SELECTIVE_PRIOR_PROJECTION_INVALID")
        # A human confirms the finding/severity, not a fictional quote.
        # WP4 evidence flags and original offsets are preserved verbatim.
        severity = proposed_severity(raw)
        if severity is None:
            raise StaleCandidateError("SELECTIVE_SEVERITY_UNASSESSED")
        confirmed.append(RiskItem.model_validate({
            **raw, "severity": severity, "severity_proposed": None, "severity_status": None,
        }))
    projection: dict[str, Any] = {
        "schema": SCHEMA, "kind": PROJECTION, "binding": binding.as_json(),
        "previous_binding": dict(previous_binding) if previous_binding else None,
        "confirmations": entries,
    }
    if removals:
        projection["removals"] = removals
    return DocumentArtifact(
        document_id=str(binding.document_id),
        document_revision_id=str(candidate["document_revision_id"]),
        doc_type=str(candidate["doc_type"]),
        document_category=candidate.get("document_category"),
        extracted_risks=confirmed,
        selective_review=projection,
    )
