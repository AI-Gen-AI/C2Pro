"""Living alerts: reconcile RISK alerts when a NEW revision of a document is approved.

Called by the trusted materializer (C3b-1) inside its transaction, after revision B's
analysis is written and before B's own alerts are inserted. Nothing here commits, calls a
provider or enqueues work: it only reads revision B's persisted clauses and rewrites the
state of alerts that belong to an EARLIER revision of the SAME document.

Identity of a finding across revisions (no schema change):

* the verified source quote (whitespace-normalised, case-folded), when the finding has one;
* otherwise the extractor's clause label plus its title.

For every live (open / acknowledged) or dismissed RISK alert of the document:

=====================  =====================================  ==================================
alert                  the quote still exists in revision B   the quote is gone from revision B
=====================  =====================================  ==================================
open / acknowledged    stays as it is, linked to B evidence   "Resuelta por cambio de versión"
dismissed              stays dismissed (human decision kept)  a B finding on the same clause
                                                              reopens it, with the reason;
                                                              otherwise it only gets a note
=====================  =====================================  ==================================

A B finding that matches no existing alert becomes a new alert (the caller inserts it). Human
decisions are never erased: the reviewer columns stay, and the previous decision is copied
into the alert history entry that explains the change.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select

RESOLVED_REASON = "Resuelta por cambio de versión"
HISTORY_ACTION = "revision_reconciled"

_LIVE = {"open", "acknowledged"}


def _norm(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def finding_identity(raw: Mapping[str, Any]) -> str | None:
    """Stable identity of a RISK finding across revisions, or None when it has none."""
    quote = _norm(raw.get("source_quote"))
    if quote:
        return "q:" + hashlib.sha256(quote.encode()).hexdigest()
    clause, title = _norm(raw.get("clause_ref")), _norm(raw.get("title") or raw.get("summary"))
    if not title:
        return None
    return "t:" + hashlib.sha256(f"{clause}|{title}".encode()).hexdigest()


@dataclass(frozen=True)
class PriorAlert:
    id: UUID
    title: str
    status: str
    approval_status: str
    raw: Mapping[str, Any]
    metadata: Mapping[str, Any]
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    review_comment: str | None = None


@dataclass(frozen=True)
class RevisionClause:
    id: UUID
    text: str


@dataclass(frozen=True)
class AlertChange:
    alert_id: UUID
    title: str
    outcome: str  # kept | resolved | reopened | dismissed_kept
    reason: str
    previous_status: str
    matched_risk_index: int | None = None
    clause_id: UUID | None = None


@dataclass
class Reconciliation:
    changes: list[AlertChange] = field(default_factory=list)
    create_indexes: list[int] = field(default_factory=list)

    def summary(self, *, from_rev_no: int | None, to_rev_no: int | None) -> dict[str, Any]:
        return {
            "from_rev_no": from_rev_no,
            "to_rev_no": to_rev_no,
            "created": len(self.create_indexes),
            "changes": [
                {
                    "alert_id": str(change.alert_id),
                    "title": change.title,
                    "outcome": change.outcome,
                    "reason": change.reason,
                    "previous_status": change.previous_status,
                }
                for change in self.changes
            ],
        }


@dataclass
class ReconcileContext:
    """What the materializer knows; ``result`` is filled in once the plan is applied."""

    tenant_id: UUID
    project_id: UUID
    document_id: UUID
    revision_id: UUID
    result: dict[str, Any] | None = None
    # ADR-034 callers already have provisional alert rows. They use these
    # identities to avoid a second live row when ADR-033 retains an alert.
    matched_live_alerts: dict[int, list[UUID]] = field(default_factory=dict)
    trusted_projection_only: bool = False


def _clause_containing(quote: str, clauses: Sequence[RevisionClause]) -> UUID | None:
    needle = _norm(quote)
    if not needle:
        return None
    for clause in clauses:
        if needle in _norm(clause.text):
            return clause.id
    return None


def plan_reconciliation(
    prior: Sequence[PriorAlert],
    clauses: Sequence[RevisionClause],
    risks: Sequence[Mapping[str, Any]],
    *,
    to_rev_no: int | None,
) -> Reconciliation:
    """Pure decision table (see module docstring). No I/O."""
    version = f"versión {to_rev_no}" if to_rev_no is not None else "la nueva versión"
    revision_text = " ".join(_norm(clause.text) for clause in clauses)
    identities = [finding_identity(risk) for risk in risks]
    consumed: set[int] = set()
    plan = Reconciliation()

    def match_index(raw: Mapping[str, Any]) -> int | None:
        wanted = finding_identity(raw)
        return next(
            (i for i, identity in enumerate(identities) if wanted is not None and identity == wanted),
            None,
        )

    for alert in prior:
        quote = _norm(alert.raw.get("source_quote"))
        exists = bool(quote and quote in revision_text)
        index = match_index(alert.raw)
        if index is not None and not exists and not quote:
            exists = True  # a quote-less finding is "present" when B re-found it
        live = alert.status in _LIVE
        if exists:
            if index is not None:
                consumed.add(index)
            clause_id = _clause_containing(quote, clauses) if quote else None
            if live:
                reason = f"Sigue presente en la {version}."
                plan.changes.append(AlertChange(alert.id, alert.title, "kept", reason, alert.status, index, clause_id))
            else:
                reason = f"Descartada antes; el texto sigue igual en la {version}."
                plan.changes.append(AlertChange(alert.id, alert.title, "dismissed_kept", reason, alert.status, index, clause_id))
            continue
        if live:
            reason = f"La cláusula o la cita que la originó ya no existe en la {version}."
            plan.changes.append(AlertChange(alert.id, alert.title, "resolved", reason, alert.status))
            continue
        # Dismissed and the quote is gone: a B finding on the same clause is the text "reappearing changed".
        label = _norm(alert.raw.get("clause_ref"))
        changed = next(
            (
                i
                for i, risk in enumerate(risks)
                if label and i not in consumed and _norm(risk.get("clause_ref")) == label
            ),
            None,
        )
        if changed is not None:
            consumed.add(changed)
            reason = f"Reabierta: el texto de la cláusula cambió en la {version} y el hallazgo vuelve a aparecer."
            plan.changes.append(AlertChange(alert.id, alert.title, "reopened", reason, alert.status, changed))
        else:
            reason = f"Descartada antes; la cláusula ya no existe en la {version}."
            plan.changes.append(AlertChange(alert.id, alert.title, "dismissed_kept", reason, alert.status))

    plan.create_indexes = [i for i in range(len(risks)) if i not in consumed]
    return plan


async def _load_prior(session: Any, ctx: ReconcileContext) -> list[PriorAlert]:
    from src.analysis.adapters.persistence.models import Alert, Analysis, DocumentArtifactORM
    from src.analysis.domain.enums import AlertStatus, AlertType

    rows = (
        await session.execute(
            select(Alert)
            .join(Analysis, Analysis.id == Alert.analysis_id)
            .join(DocumentArtifactORM, DocumentArtifactORM.artifact_id == Analysis.source_artifact_id)
            .where(
                Alert.tenant_id == ctx.tenant_id,
                Alert.project_id == ctx.project_id,
                Alert.alert_type == AlertType.RISK,
                Alert.status.in_([AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED, AlertStatus.DISMISSED]),
                DocumentArtifactORM.tenant_id == ctx.tenant_id,
                DocumentArtifactORM.document_id == ctx.document_id,
                DocumentArtifactORM.document_revision_id.is_not(None),
                DocumentArtifactORM.document_revision_id != ctx.revision_id,
            )
            .order_by(Alert.created_at, Alert.id)
            .with_for_update(of=Alert)
        )
    ).scalars().all()
    prior: list[PriorAlert] = []
    for row in rows:
        metadata = dict(row.alert_metadata or {})
        if ctx.trusted_projection_only:
            from src.analysis.domain.selective_review import marker

            prior_marker = marker(metadata)
            if prior_marker is not None and (
                metadata.get("coverage_notice") is not None
                or (prior_marker.get("decision") or {}).get("action") != "CONFIRMED"
                or row.approval_status.value != "approved"
            ):
                # Prior provisional/dismissed findings were never trusted.
                # Their immutable decision/history is not a reconciliation input.
                continue
        raw = metadata.get("raw")
        prior.append(
            PriorAlert(
                id=row.id,
                title=row.title,
                status=row.status.value,
                approval_status=row.approval_status.value,
                raw=raw if isinstance(raw, dict) else {"title": row.title},
                metadata=metadata,
                reviewed_by=row.reviewed_by,
                reviewed_at=row.reviewed_at,
                review_comment=row.review_comment,
            )
        )
    return prior


async def _load_clauses_and_rev_no(session: Any, ctx: ReconcileContext) -> tuple[list[RevisionClause], int | None]:
    from src.documents.adapters.persistence.models import ClauseORM
    from src.temporal.adapters.persistence.models import DocumentRevisionORM

    rows = (
        await session.execute(
            select(ClauseORM.id, ClauseORM.full_text).where(
                ClauseORM.tenant_id == ctx.tenant_id,
                ClauseORM.document_id == ctx.document_id,
                ClauseORM.revision_id == ctx.revision_id,
            )
        )
    ).all()
    rev_no = await session.scalar(
        select(DocumentRevisionORM.rev_no).where(
            DocumentRevisionORM.tenant_id == ctx.tenant_id,
            DocumentRevisionORM.revision_id == ctx.revision_id,
        )
    )
    return [RevisionClause(row.id, row.full_text or "") for row in rows], rev_no


def _history_entry(change: AlertChange, alert: PriorAlert, ctx: ReconcileContext, rev_no: int | None, now: datetime) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "action": HISTORY_ACTION,
        "outcome": change.outcome,
        "reason": change.reason,
        "to_revision_id": str(ctx.revision_id),
        "to_rev_no": rev_no,
        "previous_status": alert.status,
        "previous_approval_status": alert.approval_status,
        "timestamp": now.isoformat(),
    }
    if alert.reviewed_by is not None or alert.review_comment:
        entry["previous_decision"] = {
            "reviewed_by": str(alert.reviewed_by) if alert.reviewed_by else None,
            "reviewed_at": alert.reviewed_at.isoformat() if alert.reviewed_at else None,
            "comment": alert.review_comment,
        }
    return entry


async def reconcile_risk_alerts(
    session: Any,
    ctx: ReconcileContext,
    risks: Sequence[Mapping[str, Any]],
    dtos: Sequence[Any],
) -> list[int]:
    """Apply the decision table; return the indexes of ``risks`` that need a NEW alert."""
    from src.analysis.adapters.persistence.models import Alert
    from src.analysis.domain.enums import AlertStatus
    from src.core.approval import ApprovalStatus as _Approval

    prior = await _load_prior(session, ctx)
    clauses, rev_no = await _load_clauses_and_rev_no(session, ctx)
    plan = plan_reconciliation(prior, clauses, risks, to_rev_no=rev_no)
    now = datetime.now(UTC).replace(tzinfo=None)  # alerts timestamps are TIMESTAMP WITHOUT TIME ZONE
    by_id = {alert.id: alert for alert in prior}

    for change in plan.changes:
        row = await session.get(Alert, change.alert_id)
        alert = by_id[change.alert_id]
        if (change.matched_risk_index is not None and change.outcome in {"kept", "reopened"}
                and (not ctx.trusted_projection_only or (
                    change.outcome == "kept" and alert.approval_status == "approved"
                ))):
            ctx.matched_live_alerts.setdefault(change.matched_risk_index, []).append(change.alert_id)
        metadata = dict(row.alert_metadata or {})
        history = list(metadata.get("history") or [])
        history.append(_history_entry(change, alert, ctx, rev_no, now))
        metadata["history"] = history
        metadata["current_revision_id"] = str(ctx.revision_id)
        dto = dtos[change.matched_risk_index] if change.matched_risk_index is not None else None
        if dto is not None and change.outcome in {"kept", "reopened", "dismissed_kept"}:
            incoming = dict(dto.alert_metadata or {})
            for key in ("raw", "source_provenance"):
                if key in incoming:
                    metadata[key] = incoming[key]
        if change.clause_id is not None:
            row.source_clause_id = change.clause_id
        elif dto is not None and change.outcome in {"kept", "reopened"} and dto.source_clause_id is not None:
            row.source_clause_id = dto.source_clause_id
        if change.outcome == "resolved":
            row.status = AlertStatus.RESOLVED
            row.resolved_at = now
            row.resolved_by = None
            row.resolution_notes = RESOLVED_REASON + ". " + change.reason
            metadata["resolution_reason"] = "revision_superseded"
        elif change.outcome == "reopened":
            row.status = AlertStatus.OPEN
            row.approval_status = _Approval.PENDING
            row.resolved_at = None
            row.resolved_by = None
            if dto is not None:
                row.description = dto.description
                row.message = dto.description
        row.alert_metadata = metadata
        row.updated_at = now
    await session.flush()
    ctx.result = plan.summary(from_rev_no=None, to_rev_no=rev_no)
    return plan.create_indexes


__all__ = [
    "HISTORY_ACTION",
    "RESOLVED_REASON",
    "AlertChange",
    "PriorAlert",
    "ReconcileContext",
    "Reconciliation",
    "RevisionClause",
    "finding_identity",
    "plan_reconciliation",
    "reconcile_risk_alerts",
]
