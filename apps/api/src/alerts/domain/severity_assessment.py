"""
Severity assessment of finding-derived (N4 risk) alerts.

The ``alerts.severity`` column is NOT NULL, so a risk alert created from a
finding without any severity is persisted with a LOW placeholder. That
placeholder is storage, not an assessment: the review of the same finding
shows "pending assessment". This module states, from the finding itself,
whether the alert severity is assessed, only proposed by AI, or unassessed,
using the same precedence as the review finding presentation
(``severity_proposed`` first, then the reported ``severity``).

Pure functions: no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

SeverityStatus = Literal["ASSESSED", "PROPOSED_UNVALIDATED", "UNASSESSED"]
SeverityValue = Literal["critical", "high", "medium", "low"]

SEVERITY_STATUSES: frozenset[str] = frozenset({"ASSESSED", "PROPOSED_UNVALIDATED", "UNASSESSED"})
_SEVERITIES: dict[str, SeverityValue] = {
    "critical": "critical",
    "high": "high",
    "medium": "medium",
    "low": "low",
}
# Same fields, same precedence as AlertGenerator._map_risk_severity.
_ASSESSED_FIELDS = ("severity", "impact_level", "impact")


def _severity(value: object) -> SeverityValue | None:
    if not isinstance(value, str):
        return None
    return _SEVERITIES.get(value.strip().lower())


def assess_finding_severity(
    item: Mapping[str, Any],
) -> tuple[SeverityStatus, SeverityValue | None]:
    """Return ``(status, proposed)`` for one finding/risk payload.

    - a valid ``severity_proposed`` -> ``PROPOSED_UNVALIDATED`` (AI proposal,
      human confirmation pending);
    - otherwise, when no proposal was made, a valid reported severity ->
      ``ASSESSED``;
    - anything else -> ``UNASSESSED``. A LOW default is never an assessment.
    """
    proposed = _severity(item.get("severity_proposed"))
    if proposed is not None:
        return "PROPOSED_UNVALIDATED", proposed
    if item.get("severity_proposed") is None and any(
        _severity(item.get(field)) is not None for field in _ASSESSED_FIELDS
    ):
        return "ASSESSED", None
    return "UNASSESSED", None


def severity_assessment_metadata(item: Mapping[str, Any]) -> dict[str, str | None]:
    """The persisted (JSONB) form of :func:`assess_finding_severity`."""
    status, proposed = assess_finding_severity(item)
    return {"status": status, "proposed": proposed}


def read_severity_assessment(
    value: object,
) -> tuple[SeverityStatus, SeverityValue | None] | None:
    """Parse a persisted assessment; ``None`` when absent or malformed."""
    if not isinstance(value, Mapping):
        return None
    status = value.get("status")
    if status not in SEVERITY_STATUSES:
        return None
    proposed = _severity(value.get("proposed"))
    if status == "PROPOSED_UNVALIDATED":
        if proposed is None:
            return None
        return "PROPOSED_UNVALIDATED", proposed
    return status, None
