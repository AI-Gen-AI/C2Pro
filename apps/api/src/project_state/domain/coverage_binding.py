"""Binding of a RiskCoverage to the exact canonical ProjectState it describes.

Coverage persisted or computed for one state must never be applied to another
(older/newer) state: the fingerprint covers project, tenant, revision ids and
the clause and risk entity ids. A missing or mismatching coverage resolves to
``unknown`` (never complete/clean).
"""

from __future__ import annotations

import json
from hashlib import sha256

from src.project_state.domain.aggregate import ProjectState
from src.project_state.domain.coverage import RiskCoverage, unknown_coverage


def _digest(text: str | None) -> str:
    normalized = " ".join((text or "").split())
    return sha256(normalized.encode("utf-8")).hexdigest()


def state_fingerprint(state: ProjectState) -> str:
    """Hash of the evidence that determines inclusion, not just entity ids.

    Per clause: id, source revision and a content hash. Per risk: id, the
    verification status, a hash of the normalized quote and the anchored clause
    id. Changing any of those while keeping the ids changes the fingerprint.
    """
    material = {
        "project": str(state.project_id),
        "tenant": str(state.tenant_id),
        "revisions": sorted(str(r) for r in state.document_revision_ids),
        "clauses": sorted(
            (str(c.entity_id), str(c.source_revision_id), _digest(c.text)) for c in state.clauses
        ),
        "risks": sorted(
            (
                str(r.entity_id),
                str(r.payload.source_quote_status),
                _digest(r.payload.source_quote),
                str(r.evidence[0].ref_id) if r.evidence else "",
            )
            for r in state.risks
        ),
    }
    return sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


def bind_coverage(state: ProjectState, coverage: RiskCoverage) -> ProjectState:
    """Return ``state`` carrying ``coverage`` bound to its own fingerprint."""
    bound = coverage.model_copy(update={"state_fingerprint": state_fingerprint(state)})
    return state.model_copy(update={"risk_coverage": bound})


def resolve_coverage(state: ProjectState) -> RiskCoverage:
    """Coverage of THIS state, or ``unknown`` if absent, stale or inconsistent."""
    fingerprint = state_fingerprint(state)
    coverage = state.risk_coverage
    if (
        coverage is None
        or coverage.state_fingerprint != fingerprint
        or coverage.included != len(state.risks)
    ):
        return unknown_coverage(fingerprint)
    return coverage


__all__ = ["bind_coverage", "resolve_coverage", "state_fingerprint"]
