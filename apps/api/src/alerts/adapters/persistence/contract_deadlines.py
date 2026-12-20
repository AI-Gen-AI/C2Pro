"""Transactional temporal deadline projection and canonical alert synchronization."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.domain.contract_deadline import (
    ContractDeadline,
    DeadlineStatus,
    deadline_identity,
    deadline_severity,
    extract_deadline_candidates,
    thresholds_for_project,
)
from src.analysis.adapters.persistence.models import Alert
from src.documents.application.page_span_lineage import read_a9_physical_page_map


def current_date() -> date:
    return datetime.now(UTC).date()


async def _history(session, row, event_type, previous, new, as_of, reason, actor_id=None):
    event = {
        "event_type": event_type,
        "previous_value": previous,
        "new_value": new,
        "as_of": as_of,
        "reason": reason,
        "actor_id": actor_id,
    }
    await session.execute(
        text("""
        INSERT INTO contract_deadline_history
            (deadline_id, tenant_id, event_type, previous_value, new_value, as_of, reason, actor_id)
        VALUES (:id, :tenant_id, :event_type, :previous_value, :new_value, :as_of, :reason, :actor_id)
    """),
        {"id": row["id"], "tenant_id": row["tenant_id"], **event},
    )
    return {
        **event,
        "as_of": as_of.isoformat(),
        "actor_id": str(actor_id) if actor_id else None,
        "from": previous,
        "to": new,
        "timestamp": datetime.now(UTC).isoformat(),
    }


async def _sync_alert(session, row, as_of, *, reason="clock", actor_id=None, new_status=None):
    previous = row["severity"]
    old_status = row["user_status"]
    status = DeadlineStatus(new_status if new_status is not None else old_status)
    severity = deadline_severity(
        row["due_date"], as_of, status, thresholds_for_project(row["project_id"])
    )
    value = severity.value if severity is not None else None
    if row["retired"]:
        value = None
    events = []
    if row["retired"]:
        events.append(await _history(session, row, "retired", "active", "retired", as_of, reason))
    if new_status is not None:
        events.append(
            await _history(
                session, row, "status", old_status, status.value, as_of, reason, actor_id
            )
        )
    if previous != value or row["evaluated_as_of"] is None:
        events.append(
            await _history(session, row, "severity", previous, value, as_of, reason, actor_id)
        )
    await session.execute(
        text("""
        UPDATE contract_deadlines SET user_status = :status, severity = :severity,
            evaluated_as_of = :as_of WHERE id = :id AND tenant_id = :tenant_id
    """),
        {
            "status": status.value,
            "severity": value,
            "as_of": as_of,
            "id": row["id"],
            "tenant_id": row["tenant_id"],
        },
    )

    alert = (
        await session.execute(
            select(Alert)
            .where(
                Alert.id == row["id"],
                Alert.tenant_id == row["tenant_id"],
                Alert.project_id == row["project_id"],
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if alert is None:
        alert = Alert(
            id=row["id"],
            tenant_id=row["tenant_id"],
            project_id=row["project_id"],
            source_clause_id=row["clause_id"],
            rule_id="contract_deadline",
            category="schedule",
            title=row["title"][:255] or "Plazo contractual",
            message=row["quote"],
            description=row["quote"],
            alert_type="risk",
            severity=value or "low",
            status="open",
        )
        session.add(alert)
    metadata = dict(alert.alert_metadata or {})
    metadata.update(
        {
            "deadline_id": str(row["id"]),
            "revision_id": str(row["revision_id"]),
            "due_date": row["due_date"].isoformat() if row["due_date"] else None,
            "unresolved_reason": row["unresolved_reason"],
            "quote": row["quote"],
            "page": row["page"],
            "page_end": row["page_end"],
            "deadline_status": status.value,
            "severity": value,
            "as_of": as_of.isoformat(),
        }
    )
    if events:
        metadata["history"] = [*metadata.get("history", []), *events]
    alert.alert_metadata = metadata
    if value is not None:
        alert.severity = value
    resolved = status == DeadlineStatus.COMPLETED or row["retired"]
    # A generic alert resolution cannot suppress an overdue contractual obligation.
    alert.status = "resolved" if resolved else "open"
    if resolved and alert.resolved_at is None:
        alert.resolved_at = datetime.now(UTC).replace(tzinfo=None)
    elif not resolved:
        alert.resolved_at = None
    await session.flush()


def _scope(tenant_id, project_id, document_id, revision_id):
    return {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "document_id": document_id,
        "revision_id": revision_id,
    }


async def get_deadline(session, tenant_id, project_id, deadline_id, *, lock=False):
    query = """
        SELECT d.* FROM contract_deadlines d JOIN document_revisions r
            ON r.revision_id = d.revision_id
        WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id AND d.id=:deadline_id
            AND NOT d.retired AND r.valid_to IS NULL
    """
    if lock:
        query += " FOR UPDATE OF d"
    return (
        (
            await session.execute(
                text(query),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "deadline_id": deadline_id,
                },
            )
        )
        .mappings()
        .one_or_none()
    )


async def list_deadlines(session, tenant_id, project_id):
    return (
        (
            await session.execute(
                text("""
        SELECT d.* FROM contract_deadlines d JOIN document_revisions r ON r.revision_id=d.revision_id
        WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id AND NOT d.retired AND r.valid_to IS NULL
        ORDER BY d.due_date NULLS LAST, d.id
    """),
                {"tenant_id": tenant_id, "project_id": project_id},
            )
        )
        .mappings()
        .all()
    )


async def change_status(session, row, status, comment, actor_id, as_of):
    if status in {DeadlineStatus.AT_RISK, DeadlineStatus.COMPLETED} and not (comment or "").strip():
        raise ValueError("El comentario es obligatorio")
    await _sync_alert(
        session, row, as_of, reason=comment or "user_status", actor_id=actor_id, new_status=status
    )
    return await get_deadline(session, row["tenant_id"], row["project_id"], row["id"])


async def reevaluate_project(session, tenant_id, project_id, as_of, *, superseded_document=None):
    query = """
        SELECT d.*, r.valid_to FROM contract_deadlines d
        JOIN document_revisions r ON r.revision_id=d.revision_id
        WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id AND NOT d.retired
    """
    params = {"tenant_id": tenant_id, "project_id": project_id}
    if superseded_document is not None:
        query += " AND d.document_id=:document_id AND r.valid_to IS NOT NULL"
        params["document_id"] = superseded_document
    query += " ORDER BY d.id FOR UPDATE OF d"
    rows = (await session.execute(text(query), params)).mappings().all()
    for row in rows:
        if row["valid_to"] is not None:
            await session.execute(
                text(
                    "UPDATE contract_deadlines SET retired=true WHERE id=:id AND tenant_id=:tenant_id"
                ),
                {"id": row["id"], "tenant_id": tenant_id},
            )
            await _sync_alert(
                session, {**row, "retired": True}, as_of, reason="revision_superseded"
            )
        else:
            await _sync_alert(session, row, as_of, reason="daily_reevaluation")
    return len(rows)


async def persist_revision_deadlines(
    session: AsyncSession,
    *,
    document,
    revision,
    parsed_text: str,
    tenant_id: UUID,
    project_id: UUID,
    document_id: UUID,
    as_of: date,
) -> int:
    if revision is None:
        return 0
    revision_id = revision.revision_id
    await reevaluate_project(session, tenant_id, project_id, as_of, superseded_document=document_id)
    page_map = read_a9_physical_page_map(
        document.document_metadata,
        parsed_text=parsed_text,
        revision=revision,
    )
    if not page_map:
        return 0
    clauses = (
        (
            await session.execute(
                text("""
        SELECT id, title, full_text, text_start_offset, text_end_offset
        FROM clauses WHERE tenant_id=:tenant_id AND project_id=:project_id
            AND document_id=:document_id AND revision_id=:revision_id
        ORDER BY text_start_offset, id
    """),
                _scope(tenant_id, project_id, document_id, revision_id),
            )
        )
        .mappings()
        .all()
    )
    count = 0
    for clause in clauses:
        start, end = clause["text_start_offset"], clause["text_end_offset"]
        if start is None or end is None or parsed_text[start:end] != clause["full_text"]:
            continue
        for candidate in extract_deadline_candidates(clause["full_text"]):
            first, last = start + candidate.start, start + candidate.end
            spans = [
                s for s in page_map["spans"] if s["start_offset"] < last and s["end_offset"] > first
            ]
            if not spans or spans[0]["start_offset"] > first or spans[-1]["end_offset"] < last:
                continue
            cursor = first
            for span in spans:
                if parsed_text[cursor : max(cursor, span["start_offset"])].strip():
                    break
                cursor = max(cursor, span["end_offset"])
            else:
                if cursor < last:
                    continue
                deadline = ContractDeadline(
                    id=deadline_identity(revision_id, clause["id"], candidate.start),
                    revision_id=revision_id,
                    clause_id=clause["id"],
                    title=clause["title"] or "Plazo contractual",
                    quote=candidate.quote,
                    page=spans[0]["page"],
                    page_end=spans[-1]["page"],
                    due=candidate.due,
                    unresolved_reason=candidate.unresolved_reason,
                )
                params = {
                    **_scope(tenant_id, project_id, document_id, revision_id),
                    "id": deadline.id,
                    "clause_id": deadline.clause_id,
                    "title": deadline.title,
                    "quote": deadline.quote,
                    "page": deadline.page,
                    "page_end": deadline.page_end,
                    "due_date": deadline.due,
                    "unresolved_reason": deadline.unresolved_reason,
                }
                await session.execute(
                    text("""
                    INSERT INTO contract_deadlines
                        (id, tenant_id, project_id, document_id, revision_id, clause_id, title,
                         quote, page, page_end, due_date, unresolved_reason)
                    VALUES (:id, :tenant_id, :project_id, :document_id, :revision_id, :clause_id,
                            :title, :quote, :page, :page_end, :due_date, :unresolved_reason)
                    ON CONFLICT (id) DO NOTHING
                """),
                    params,
                )
                row = await get_deadline(session, tenant_id, project_id, params["id"], lock=True)
                if row is not None:
                    await _sync_alert(session, row, as_of, reason="contract_analysis")
                    count += 1
    return count
