"""Transactional temporal deadline projection and canonical alert synchronization."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

from src.alerts.domain.contract_deadline import (
    CONTRACT_DEADLINE_RULE_ID,
    ContractDeadline,
    DeadlineStatus,
    deadline_identity,
    deadline_severity,
    extract_deadline_candidates,
    thresholds_for_project,
)
from src.alerts.domain.deadline_schedule import (
    ScheduleActivity,
    ScheduleMatch,
    accepts_schedule_proposal,
    deadline_display_status,
    deadline_forecast_status,
    match_schedule_activity,
    schedule_proposal,
)
from src.analysis.adapters.persistence.models import Alert
from src.analysis.domain.schedule_activity_evidence import ScheduleDateState, observed_date_status
from src.documents.application.page_span_lineage import read_a9_physical_page_map
from src.documents.domain.models import Document
from src.shared_kernel.enums import AlertSeverity, AlertStatus
from src.temporal.adapters.persistence.current_revision_sql import current_revision_lateral
from src.temporal.domain.document_revision import DocumentRevision

DeadlineRow = Mapping[str, Any]

# C3a is the same trusted-current authority used by the other contract readers.
_CURRENT_CONTRACT = f"CROSS JOIN LATERAL {current_revision_lateral('d.document_id', 'd.tenant_id')} AS current_contract"
# The structured reference comes from the exact persisted source row, not its quote
# or its title. Internal parser IDs (e.g. AUTO-001) are not clause numbers.
_DEADLINE_CLAUSE = """LEFT JOIN clauses c ON c.id = d.clause_id
    AND c.tenant_id = d.tenant_id AND c.project_id = d.project_id
    AND c.document_id = d.document_id AND c.revision_id = d.revision_id"""
_DISPLAY_CLAUSE = (
    "CASE WHEN btrim(c.clause_code) ~ '^[0-9]+([.][0-9]+)*$' "
    "THEN btrim(c.clause_code) END AS verified_clause"
)
_CANONICAL_DEADLINE = "current_contract.canonical AND current_contract.revision_id = d.revision_id"


def _deadline_evidence_projection(include_verified_clause: bool) -> tuple[str, str]:
    # Only evidence views need permission to read the clause table. Internal
    # consumers of deadline dates and status keep their narrower permissions.
    return (f", {_DISPLAY_CLAUSE}", _DEADLINE_CLAUSE) if include_verified_clause else ("", "")


def canonical_deadline_alert_filter() -> TextClause:
    """Filter general alert lists without changing the visibility of other alert rules."""
    return text(f"""
        (alerts.rule_id IS DISTINCT FROM '{CONTRACT_DEADLINE_RULE_ID}' OR EXISTS (
            SELECT 1 FROM contract_deadlines d {_CURRENT_CONTRACT}
            WHERE d.id = alerts.id AND d.tenant_id = alerts.tenant_id
                AND d.project_id = alerts.project_id AND NOT d.retired AND {_CANONICAL_DEADLINE}
        ))
    """)


async def lock_project_schedule_projection(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
) -> None:
    """Serialize deadline writers in the same project lock order as contract approval."""
    # Approval may already hold the stronger FOR UPDATE project lock. Take the
    # FK's key-share lock BEFORE the advisory lock, so an insert cannot block
    # on an approving transaction which is itself waiting for our advisory.
    await session.execute(
        text("SELECT id FROM projects WHERE id = :project AND tenant_id = :tenant FOR KEY SHARE"),
        {"project": project_id, "tenant": tenant_id},
    )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"contract_deadline_schedule/{tenant_id}/{project_id}"},
    )


def _source_date(value: object) -> object:
    # Structured-source JSON stringifies native XLSX date cells as a naive
    # midnight timestamp. Never truncate an arbitrary time or timezone.
    if isinstance(value, str) and value.endswith(" 00:00:00"):
        return value.removesuffix(" 00:00:00")
    return value


async def _schedule_activities(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
) -> tuple[ScheduleActivity, ...]:
    # For a provisional schedule proposal the input is the uploaded schedule,
    # not WBS, RAG or an approved baseline. A superseded or unparsed revision
    # cannot silently provide dates for the current upload.
    rows = (
        (
            await session.execute(
                text("""
            SELECT u.revision_id, u.source_locator, u.payload
            FROM document_source_units u
            JOIN document_revisions r
                ON r.revision_id=u.revision_id AND r.document_id=u.document_id
                AND r.project_id=u.project_id AND r.tenant_id=u.tenant_id
                AND r.blob_hash=u.blob_hash
            JOIN documents d ON d.id=u.document_id AND d.project_id=u.project_id
                AND d.tenant_id=u.tenant_id
            WHERE u.tenant_id=:tenant_id AND u.project_id=:project_id
                AND u.family='schedule' AND u.payload->>'kind'='activity'
                AND d.document_type::text='schedule' AND r.valid_to IS NULL
            """),
                {"tenant_id": tenant_id, "project_id": project_id},
            )
        )
        .mappings()
        .all()
    )
    activities = []
    for row in rows:
        payload = row["payload"]
        name = payload.get("task")
        if not isinstance(name, str) or not name.strip():
            continue
        _, finish, state, _ = observed_date_status(
            _source_date(payload.get("start_date")),
            _source_date(payload.get("end_date")),
        )
        activities.append(
            ScheduleActivity(
                uuid5(row["revision_id"], f"schedule_activity/{row['source_locator']}"),
                name.strip(),
                finish if state == ScheduleDateState.SOURCE_DATES_OBSERVED else None,
            )
        )
    return tuple(activities)


def _schedule_match(
    row: DeadlineRow,
    as_of: date,
    activities: tuple[ScheduleActivity, ...],
) -> dict[str, str | float] | None:
    due = row["due_date"]
    if not accepts_schedule_proposal(due, as_of) or row["retired"]:
        return None
    match: ScheduleMatch | None = match_schedule_activity(
        row["title"], row["quote"], due, activities
    )
    return match.as_payload() if match is not None else None


def current_date() -> date:
    return datetime.now(UTC).date()


async def _history(
    session: AsyncSession,
    row: DeadlineRow,
    event_type: str,
    previous: str | None,
    new: str | None,
    as_of: date,
    reason: str,
    actor_id: UUID | None = None,
) -> dict[str, Any]:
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


async def _record_alert_changes(
    session: AsyncSession,
    row: DeadlineRow,
    as_of: date,
    reason: str,
    actor_id: UUID | None,
    new_status: DeadlineStatus | None,
    value: str | None,
    restored: bool,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if row["retired"]:
        events.append(await _history(session, row, "retired", "active", "retired", as_of, reason))
    elif restored:
        events.append(await _history(session, row, "retired", "retired", "active", as_of, reason))
    if new_status is not None:
        events.append(
            await _history(
                session,
                row,
                "status",
                row["user_status"],
                new_status.value,
                as_of,
                reason,
                actor_id,
            )
        )
    if row["severity"] != value or row["evaluated_as_of"] is None:
        events.append(
            await _history(
                session, row, "severity", row["severity"], value, as_of, reason, actor_id
            )
        )
    return events


async def _sync_alert(
    session: AsyncSession,
    row: DeadlineRow,
    as_of: date,
    *,
    reason: str = "clock",
    actor_id: UUID | None = None,
    new_status: DeadlineStatus | None = None,
    restored: bool = False,
) -> None:
    old_status = row["user_status"]
    status = DeadlineStatus(new_status if new_status is not None else old_status)
    severity = deadline_severity(row["due_date"], as_of, thresholds_for_project(row["project_id"]))
    value = severity.value if severity is not None else None
    if row["retired"]:
        value = None
    events = await _record_alert_changes(
        session, row, as_of, reason, actor_id, new_status, value, restored
    )
    match = row["schedule_match"]
    if row["retired"] or not accepts_schedule_proposal(row["due_date"], as_of):
        match = None
    await session.execute(
        text("""
        UPDATE contract_deadlines SET user_status = :status, severity = :severity,
            schedule_match = CAST(:schedule_match AS jsonb), evaluated_as_of = :as_of,
            retired = :retired WHERE id = :id AND tenant_id = :tenant_id
    """),
        {
            "status": status.value,
            "schedule_match": json.dumps(match) if match else None,
            "severity": value,
            "as_of": as_of,
            "retired": row["retired"],
            "id": row["id"],
            "tenant_id": row["tenant_id"],
        },
    )

    alert = await _get_or_create_alert(session, row, value)
    if alert is not None:
        _apply_alert_projection(alert, row, as_of, status, value, match, events)
    await session.flush()


async def _get_or_create_alert(
    session: AsyncSession,
    row: DeadlineRow,
    value: str | None,
) -> Alert | None:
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
    if alert is None and not row["retired"]:
        alert = Alert(
            id=row["id"],
            tenant_id=row["tenant_id"],
            project_id=row["project_id"],
            source_clause_id=row["clause_id"],
            rule_id=CONTRACT_DEADLINE_RULE_ID,
            category="schedule",
            title=row["title"][:255] or "Plazo contractual",
            message=row["quote"],
            description=row["quote"],
            alert_type="risk",
            severity=value or "low",
            status="open",
        )
        session.add(alert)
    return alert


def _apply_alert_projection(
    alert: Alert,
    row: DeadlineRow,
    as_of: date,
    status: DeadlineStatus,
    value: str | None,
    match: dict[str, Any] | None,
    events: list[dict[str, Any]],
) -> None:
    proposal = schedule_proposal(
        row["due_date"],
        as_of,
        date.fromisoformat(match["planned_date"]) if match else None,
    )
    display_status = deadline_display_status(row["due_date"], as_of, status, proposal)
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
            "forecast_status": deadline_forecast_status(status),
            "display_status": display_status.value,
            "proposal": proposal.value,
            "schedule_match": match,
            "severity": value,
            "as_of": as_of.isoformat(),
        }
    )
    if events:
        metadata["history"] = [*metadata.get("history", []), *events]
    alert.alert_metadata = metadata
    if value is not None:
        alert.severity = AlertSeverity(value)
    resolved = status == DeadlineStatus.COMPLETED or row["retired"]
    # A generic alert resolution cannot suppress an overdue contractual obligation.
    alert.status = AlertStatus.RESOLVED if resolved else AlertStatus.OPEN
    if resolved and alert.resolved_at is None:
        alert.resolved_at = datetime.now(UTC).replace(tzinfo=None)
    elif not resolved:
        alert.resolved_at = None


def _scope(
    tenant_id: UUID, project_id: UUID, document_id: UUID, revision_id: UUID
) -> dict[str, UUID]:
    return {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "document_id": document_id,
        "revision_id": revision_id,
    }


async def get_deadline(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
    deadline_id: UUID,
    *,
    lock: bool = False,
    include_verified_clause: bool = False,
) -> DeadlineRow | None:
    columns, join = _deadline_evidence_projection(include_verified_clause)
    query = f"""
        SELECT d.*{columns} FROM contract_deadlines d
        {join} {_CURRENT_CONTRACT}
        WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id AND d.id=:deadline_id
            AND NOT d.retired AND {_CANONICAL_DEADLINE}
    """
    if lock:
        await lock_project_schedule_projection(session, tenant_id, project_id)
        query += " FOR UPDATE OF d"
    row = (
        (
            await session.execute(
                text(query),
                {"tenant_id": tenant_id, "project_id": project_id, "deadline_id": deadline_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row is not None else None


async def list_deadlines(
    session: AsyncSession, tenant_id: UUID, project_id: UUID, *, include_verified_clause: bool = False
) -> list[DeadlineRow]:
    columns, join = _deadline_evidence_projection(include_verified_clause)
    rows = (
        (
            await session.execute(
                text(f"""
            SELECT d.*{columns} FROM contract_deadlines d
            {join} {_CURRENT_CONTRACT}
            WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id
                AND NOT d.retired AND {_CANONICAL_DEADLINE}
            ORDER BY d.due_date NULLS LAST, d.id
            """),
                {"tenant_id": tenant_id, "project_id": project_id},
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


async def change_status(
    session: AsyncSession,
    row: DeadlineRow,
    status: DeadlineStatus,
    comment: str | None,
    actor_id: UUID,
    as_of: date,
    *,
    include_verified_clause: bool = False,
) -> DeadlineRow | None:
    if status in {DeadlineStatus.AT_RISK, DeadlineStatus.COMPLETED} and not (comment or "").strip():
        raise ValueError("El comentario es obligatorio")
    effective_date = max(as_of, row["evaluated_as_of"] or as_of)
    await _sync_alert(
        session,
        row,
        effective_date,
        reason=(comment or "").strip() or "user_status",
        actor_id=actor_id,
        new_status=status,
    )
    return await get_deadline(
        session, row["tenant_id"], row["project_id"], row["id"],
        include_verified_clause=include_verified_clause,
    )


async def reevaluate_project(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
    as_of: date,
    *,
    document_id: UUID | None = None,
    reason: str = "daily_reevaluation",
) -> int:
    await lock_project_schedule_projection(session, tenant_id, project_id)
    query = f"""
        SELECT d.*, (r.rev_no < approved.rev_no) AS superseded
        FROM contract_deadlines d
        JOIN document_revisions r ON r.revision_id=d.revision_id
        {_CURRENT_CONTRACT}
        JOIN document_revisions approved ON approved.revision_id=current_contract.revision_id
        WHERE d.tenant_id=:tenant_id AND d.project_id=:project_id AND current_contract.canonical
            AND (d.revision_id=approved.revision_id OR (NOT d.retired AND r.rev_no < approved.rev_no))
    """
    params = {"tenant_id": tenant_id, "project_id": project_id}
    if document_id is not None:
        query += " AND d.document_id=:document_id"
        params["document_id"] = document_id
    query += " ORDER BY d.id FOR UPDATE OF d"
    rows = (await session.execute(text(query), params)).mappings().all()
    activities: tuple[ScheduleActivity, ...] = ()
    if any(
        not row["superseded"] and accepts_schedule_proposal(row["due_date"], as_of) for row in rows
    ):
        activities = await _schedule_activities(session, tenant_id, project_id)
    for result in rows:
        row = dict(result)
        effective_date = max(as_of, row["evaluated_as_of"] or as_of)
        if row["superseded"]:
            await _sync_alert(
                session, {**row, "retired": True}, effective_date, reason="revision_superseded"
            )
        else:
            restored = row["retired"]
            row["retired"] = False
            await _sync_alert(
                session,
                {**row, "schedule_match": _schedule_match(row, effective_date, activities)},
                effective_date,
                reason="trusted_revision_restored" if restored else reason,
                restored=restored,
            )
    return len(rows)


async def persist_revision_deadlines(
    session: AsyncSession,
    *,
    document: Document,
    revision: DocumentRevision | None,
    parsed_text: str,
    tenant_id: UUID,
    project_id: UUID,
    document_id: UUID,
    as_of: date,
) -> int:
    if revision is None:
        return 0
    revision_id = revision.revision_id
    await lock_project_schedule_projection(session, tenant_id, project_id)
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
    scope = _scope(tenant_id, project_id, document_id, revision_id)
    for result in clauses:
        for deadline in _clause_deadlines(
            dict(result), parsed_text, page_map["spans"], revision_id
        ):
            await _insert_deadline(session, scope, deadline)
            count += 1
    await reevaluate_project(
        session, tenant_id, project_id, as_of, document_id=document_id, reason="contract_analysis"
    )
    return count


def _citation_pages(
    parsed_text: str,
    first: int,
    last: int,
    page_spans: list[dict[str, Any]],
) -> tuple[int, int] | None:
    spans = [s for s in page_spans if s["start_offset"] < last and s["end_offset"] > first]
    if not spans or spans[0]["start_offset"] > first or spans[-1]["end_offset"] < last:
        return None
    cursor = first
    for span in spans:
        if parsed_text[cursor : max(cursor, span["start_offset"])].strip():
            return None
        cursor = max(cursor, span["end_offset"])
    if cursor < last:
        return None
    return spans[0]["page"], spans[-1]["page"]


def _clause_deadlines(
    clause: DeadlineRow,
    parsed_text: str,
    page_spans: list[dict[str, Any]],
    revision_id: UUID,
) -> Iterator[ContractDeadline]:
    start, end = clause["text_start_offset"], clause["text_end_offset"]
    if start is None or end is None or parsed_text[start:end] != clause["full_text"]:
        return
    for candidate in extract_deadline_candidates(clause["full_text"]):
        pages = _citation_pages(
            parsed_text, start + candidate.start, start + candidate.end, page_spans
        )
        if pages is None:
            continue
        yield ContractDeadline(
            id=deadline_identity(revision_id, clause["id"], candidate.start, quote=candidate.quote),
            revision_id=revision_id,
            clause_id=clause["id"],
            title=clause["title"] or "Plazo contractual",
            quote=candidate.quote,
            page=pages[0],
            page_end=pages[1],
            due=candidate.due,
            unresolved_reason=candidate.unresolved_reason,
        )


async def _insert_deadline(
    session: AsyncSession,
    scope: dict[str, UUID],
    deadline: ContractDeadline,
) -> None:
    await session.execute(
        text("""
            INSERT INTO contract_deadlines
                (id, tenant_id, project_id, document_id, revision_id, clause_id, title,
                 quote, page, page_end, due_date, unresolved_reason)
            VALUES (:id, :tenant_id, :project_id, :document_id, :revision_id, :clause_id,
                    :title, :quote, :page, :page_end, :due_date, :unresolved_reason)
            ON CONFLICT (id) DO NOTHING
        """),
        {
            **scope,
            "id": deadline.id,
            "clause_id": deadline.clause_id,
            "title": deadline.title,
            "quote": deadline.quote,
            "page": deadline.page,
            "page_end": deadline.page_end,
            "due_date": deadline.due,
            "unresolved_reason": deadline.unresolved_reason,
        },
    )
