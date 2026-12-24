"""ADR-037 D3: S7 and structured-source trust meet on real PostgreSQL.

The workbook and its storage are local synthetic fixtures; approvals, WBS,
receipt lookup, exact row parsing and database transactions are production code.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta, timezone
from uuid import uuid4

import openpyxl
import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.analysis.application.canonical_structured_wbs_links import (
    APPROVAL,
    ApproveStructuredWBSLinkService,
    ImmutableXLSXRowReader,
)
from src.analysis.application.structured_source_trust import (
    RequestStructuredSourceTrustService,
    StructuredTrustInvalid,
)
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.documents.adapters.persistence.models import DocumentORM
from src.documents.domain.models import DocumentType
from src.health.domain.source_approval import MilestoneLink, ScheduleBaselineUse
from src.procurement.adapters.persistence.approved_need_date import (
    ApprovedNeedDate,
    NeedDateMissing,
    resolve_linked_approved_need_date,
)
from src.procurement.domain.package_deadlines import (
    FulfillmentStage,
    NotApplicable,
    ProcurementTimingOrigin,
    Route,
    TimingEvidence,
    calculate_package_deadlines,
)
from tests.modules.integration.test_adr032_structured_source_trust_pg import (
    _approver,
    _decide,
    _document,
    _request,
    _reupload,
    _Storage,
    _verifier,
    _world,
)

pytestmark = pytest.mark.asyncio
LOCATOR = "Sheet!2"


def _role(w):
    return ScheduleBaselineUse(role="schedule_baseline", contract_document_id=w["document"], milestones=(
        MilestoneLink(key="ACT-100", clause_code="4.1.2", quote_contains="synthetic clause", completion=True),
    ))


async def _request_with_role(factory, storage, w, doc):
    async with factory() as session:
        candidate = await RequestStructuredSourceTrustService(session, _verifier(storage)).execute(
            tenant_id=w["tenant"], document_id=doc["document"], revision_id=doc["revision"],
            actor_user_id=w["actor"], idempotency_key=f"need-req-{uuid4()}",
            reason="Human requests approval of the baseline", health_use=_role(w),
        )
        await session.commit()
        return candidate


async def _schedule_world(db, factory, tmp_path, *, typed_approval=True, second_activity=False):
    w, storage = await _world(db, tmp_path), _Storage()
    await db.execute(update(DocumentORM).where(DocumentORM.id == w["document"]).values(
        document_type=DocumentType.CONTRACT,
    ))
    await db.commit()
    approver = await _approver(db, w)
    source = None
    linked_locator = LOCATOR
    if second_activity:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.append(["Task", "Start Date", "End Date", "Duration", "Activity ID", "WBS Node ID"])
        sheet.append(["Approved row", "2026-11-01", "2026-11-02", 2, "ACT-100", str(w["node"])])
        sheet.append(["Linked row", "2026-12-02", "2026-12-04", 2, "ACT-200", str(w["node"])])
        path = tmp_path / "two-activities.xlsx"
        workbook.save(path)
        workbook.close()
        source = path.read_bytes()
        linked_locator = "Sheet!3"
    schedule = await _document(db, w, tmp_path, storage, family="schedule", source_bytes=source)
    candidate = (await _request_with_role(factory, storage, w, schedule) if typed_approval
                 else await _request(factory, storage, w, schedule))
    decision = await _decide(factory, storage, w, candidate, "APPROVE", actor=approver, key=f"need-dec-{uuid4()}")
    reader = ImmutableXLSXRowReader(storage, ExcelFileParser())
    async with factory() as session:
        link = await ApproveStructuredWBSLinkService(session, reader).execute(
            tenant_id=w["tenant"], project_id=w["project"], actor_user_id=w["actor"], family="schedule",
            source_document_id=schedule["document"], source_revision_id=schedule["revision"],
            expected_blob_hash=schedule["digest"], source_locator=linked_locator,
            expected_wbs_baseline_id=w["baseline"], expected_wbs_node_id=w["node"],
            approval=APPROVAL, idempotency_key="need-link-s7", reason="Human selects this exact activity",
        )
        await session.commit()
    return w, storage, approver, schedule, candidate, decision, reader, link


def _scope(w, reader, link):
    return {"reader": reader, "tenant_id": w["tenant"], "project_id": w["project"],
            "wbs_node_id": w["node"], "link_event_id": link.event_id, "cutoff": datetime.now(UTC)}


async def test_approved_link_uses_exact_activity_start_and_keeps_both_receipts(db, test_session_factory, tmp_path):
    w, _, _, schedule, _, decision, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    async with test_session_factory() as session:
        value = await resolve_linked_approved_need_date(session, **_scope(w, reader, link))
    assert isinstance(value, ApprovedNeedDate)
    assert (value.value, value.milestone_key, value.row_locator) == (date(2026, 11, 1), "ACT-100", LOCATOR)
    assert value.approval.revision_id == schedule["revision"]
    assert str(decision.event_id) in value.approval.locator
    assert value.link_evidence.event_id == link.event_id
    assert value.link_evidence.wbs_baseline_id == w["baseline"]
    assert value.link_evidence.wbs_node_id == w["node"]
    assert value.link_evidence.document_id == schedule["document"]
    source = value.on_site_input().evidence
    assert source.origin == ProcurementTimingOrigin.APPROVED_SOURCE
    assert str(link.event_id) in source.source_ref and str(decision.event_id) in source.source_ref
    no_stage = NotApplicable(TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "synthetic"))
    deadlines = calculate_package_deadlines(
        on_site=value.on_site_input(), route=Route(dict.fromkeys(FulfillmentStage, no_stage), None),
        request_offers=no_stage, award=no_stage,
    )
    assert deadlines.award_by is not None and source in deadlines.award_by.sources
    assert deadlines.request_offers_by is not None and source in deadlines.request_offers_by.sources


async def test_missing_and_foreign_links_do_not_return_dates(db, test_session_factory, tmp_path):
    w, _, _, _, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    other = await _world(db, tmp_path)
    scope = _scope(w, reader, link)
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **{**scope, "link_event_id": None}) is NeedDateMissing.NO_LINK
        for override in ({"link_event_id": uuid4()}, {"wbs_node_id": uuid4()}, {"tenant_id": other["tenant"]},
                         {"project_id": other["project"]}, {"tenant_id": other["tenant"], "project_id": other["project"]}):
            value = await resolve_linked_approved_need_date(session, **{**scope, **override})
            assert value is NeedDateMissing.UNVERIFIED_LINK


async def test_cutoff_and_timezone_compare_the_human_link_instant(db, test_session_factory, tmp_path):
    w, _, _, _, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    scope = _scope(w, reader, link)
    async with test_session_factory() as session:
        found = await resolve_linked_approved_need_date(session, **scope)
        assert isinstance(found, ApprovedNeedDate)
        boundary = found.link_evidence.approved_at
        assert await resolve_linked_approved_need_date(session, **{
            **scope, "cutoff": boundary - timedelta(microseconds=1),
        }) is NeedDateMissing.UNVERIFIED_LINK
        same_instant = boundary.astimezone(timezone(timedelta(hours=3)))
        exact = await resolve_linked_approved_need_date(session, **{**scope, "cutoff": same_instant})
        assert isinstance(exact, ApprovedNeedDate) and exact.link_evidence.cutoff == boundary
        with pytest.raises(ValueError, match="timezone"):
            await resolve_linked_approved_need_date(session, **{**scope, "cutoff": boundary.replace(tzinfo=None)})


async def test_duplicate_baselines_and_workbook_activity_ids_fail_closed(db, test_session_factory, tmp_path):
    w, storage, approver, _, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    duplicate = await _document(db, w, tmp_path, storage, family="schedule")
    candidate = await _request_with_role(test_session_factory, storage, w, duplicate)
    await _decide(test_session_factory, storage, w, candidate, "APPROVE", actor=approver, key=f"duplicate-{uuid4()}")
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **_scope(w, reader, link)) is NeedDateMissing.AMBIGUOUS_BASELINE

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["Task", "Start Date", "End Date", "Duration", "Activity ID", "WBS Node ID"])
    sheet.append(["A", "2026-11-01", "2026-11-03", 2, "ACT-100", str(w["node"])])
    sheet.append(["B", "2026-11-02", "2026-11-04", 2, "ACT-100", str(w["node"])])
    path = tmp_path / "duplicate.xlsx"
    workbook.save(path)
    workbook.close()
    invalid = await _document(db, w, tmp_path, storage, family="schedule", source_bytes=path.read_bytes())
    with pytest.raises(StructuredTrustInvalid):
        await _request_with_role(test_session_factory, storage, w, invalid)


async def test_supersession_cannot_pass_between_read_and_use_and_old_cutoff_is_not_current(
    db: AsyncSession, test_session_factory, tmp_path,
):
    w, storage, approver, schedule, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    revision = await _reupload(db, w, tmp_path, storage, schedule)
    replacement = await _request_with_role(test_session_factory, storage, w, {**schedule, "revision": revision})
    scope = _scope(w, reader, link)
    async with test_session_factory() as read_session:
        before = await resolve_linked_approved_need_date(read_session, **scope)
        assert isinstance(before, ApprovedNeedDate)
        # PostgreSQL itself reports the conflicting lock. The timeout is bounded;
        # no mocking or sleeps are needed to force this interleaving.
        async with test_session_factory() as writer_session:
            await writer_session.execute(text("SET LOCAL lock_timeout TO '500ms'"))
            with pytest.raises(DBAPIError) as blocked:
                await writer_session.execute(update(DocumentArtifactORM).where(
                    DocumentArtifactORM.document_revision_id == schedule["revision"],
                ).values(lifecycle_status="superseded"))
            assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
            await writer_session.rollback()
        await read_session.commit()
    await asyncio.wait_for(_decide(
        test_session_factory, storage, w, replacement, "APPROVE", actor=approver, key=f"supersede-{uuid4()}",
    ), timeout=10)
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **scope) is NeedDateMissing.UNVERIFIED_LINK
        assert await resolve_linked_approved_need_date(session, **{
            **scope, "cutoff": datetime.now(UTC),
        }) is NeedDateMissing.UNVERIFIED_LINK


async def test_s7_link_without_typed_date_approval_is_not_sufficient(db, test_session_factory, tmp_path):
    w, _, _, _, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path, typed_approval=False)
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **_scope(w, reader, link)) is NeedDateMissing.NO_APPROVED_BASELINE


async def test_committed_withdrawal_and_unavailable_source_both_remove_current_date(db, test_session_factory, tmp_path):
    w, _, _, schedule, candidate, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path)
    scope = _scope(w, reader, link)
    path = schedule["path"]
    original = path.read_bytes()
    path.unlink()
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **scope) is NeedDateMissing.UNVERIFIED_LINK
    path.write_bytes(original)
    async with test_session_factory() as session:
        assert isinstance(await resolve_linked_approved_need_date(session, **scope), ApprovedNeedDate)
    # Fixture-only withdrawal of the production state read by both services.
    # Exercise revocation separately from the real replacement workflow above.
    async with test_session_factory() as session:
        await session.execute(update(DocumentArtifactORM).where(
            DocumentArtifactORM.artifact_id == candidate.artifact_id,
        ).values(lifecycle_status="superseded"))
        await session.commit()
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **scope) is NeedDateMissing.UNVERIFIED_LINK


async def test_accepted_wbs_link_to_a_different_row_does_not_inherit_approval(db, test_session_factory, tmp_path):
    w, _, _, _, _, _, reader, link = await _schedule_world(db, test_session_factory, tmp_path, second_activity=True)
    assert link.source_locator == "Sheet!3"
    async with test_session_factory() as session:
        assert await resolve_linked_approved_need_date(session, **_scope(w, reader, link)) is NeedDateMissing.UNAVAILABLE_MILESTONE
