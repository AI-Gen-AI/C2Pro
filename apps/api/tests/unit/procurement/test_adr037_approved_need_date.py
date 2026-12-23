from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.analysis.domain.contracts import StructuredSource
from src.health.adapters.b10_source_receipts import UseReceipt
from src.health.domain.b10 import RevisionEvidence
from src.health.domain.source_approval import (
    ApprovedScheduleRow,
    MilestoneLink,
    ScheduleBaselineUse,
    ScheduleForecastUse,
)
from src.procurement.adapters.persistence import approved_need_date as need
from src.procurement.domain.package_deadlines import ProcurementTimingOrigin

CUTOFF = datetime(2026, 12, 23, 14, tzinfo=UTC)
POINT = "M-014"
BASELINE = ScheduleBaselineUse(role="schedule_baseline", contract_document_id=uuid4(), milestones=(
    MilestoneLink(key=POINT, clause_code="3.2", quote_contains="contrato sintético", completion=True),
))
ROW = ApprovedScheduleRow(key=POINT, date=date(2027, 1, 22), locator="Cronograma F12", basis="reference")


def receipt(use=BASELINE, rows=(ROW,)):
    return UseReceipt(uuid4(), RevisionEvidence(revision_id=uuid4(), locator="Aprobación sintética", observed_at=CUTOFF),
                      StructuredSource(family="schedule", blob_sha256="a" * 64, parser_id="synthetic",
                                       parser_version="1", row_count=len(rows), content_digest="b" * 64,
                                       health_use=use, health_schedule_rows=rows))


@pytest.fixture
def scope(monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(need, "read_health_source_receipts", read)
    return read, {"session": MagicMock(), "tenant_id": uuid4(), "project_id": uuid4(), "cutoff": CUTOFF}


@pytest.mark.asyncio
async def test_scoped_link_resolves_exact_row_and_approval_receipt(scope):
    read, args = scope
    approved = receipt()
    forecast = receipt(ScheduleForecastUse(role="schedule_forecast", baseline_revision_id=approved.evidence.revision_id,
                                          valid_until=CUTOFF), (ROW.model_copy(update={"date": date(2027, 3, 2), "basis": "forecast"}),))
    read.return_value = (forecast, approved)
    link = need.ApprovedNeedLink(approved.evidence.revision_id, POINT)
    found = await need.resolve_approved_need_date(**args, link=link)
    read.assert_awaited_once_with(*args.values())
    assert isinstance(found, need.ApprovedNeedDate)
    assert (found.value, found.milestone_key, found.row_locator, found.approval) == (ROW.date, POINT, ROW.locator, approved.evidence)
    assert found.on_site_input().value == ROW.date
    assert found.on_site_input().evidence.origin == ProcurementTimingOrigin.APPROVED_SOURCE
    assert str(approved.evidence.revision_id) in found.on_site_input().evidence.source_ref


@pytest.mark.asyncio
async def test_unlinked_need_and_naive_cutoff_do_not_read_schedule(scope):
    read, args = scope
    assert await need.resolve_approved_need_date(**args, link=None) is need.NeedDateMissing.NO_LINK
    with pytest.raises(ValueError, match="timezone"):
        await need.resolve_approved_need_date(**{**args, "cutoff": CUTOFF.replace(tzinfo=None)}, link=None)
    read.assert_not_called()
    with pytest.raises(ValueError, match="milestone key"):
        need.ApprovedNeedLink(uuid4(), " ")


@pytest.mark.asyncio
async def test_no_baseline_ambiguity_and_stale_revision_are_distinct(scope):
    read, args = scope
    approved = receipt()
    link = need.ApprovedNeedLink(approved.evidence.revision_id, POINT)
    for receipts, expected in (((), need.NeedDateMissing.NO_APPROVED_BASELINE),
                               ((approved, receipt()), need.NeedDateMissing.AMBIGUOUS_BASELINE),
                               ((receipt(),), need.NeedDateMissing.STALE_REVISION)):
        read.return_value = receipts
        assert await need.resolve_approved_need_date(**args, link=link) is expected


@pytest.mark.asyncio
async def test_no_fuzzy_match_no_inferred_rows_no_forecast_fallback(scope):
    read, args = scope
    for rows, key in (((), POINT), ((ROW, ROW), POINT), ((ROW,), POINT.lower()),
                      ((ROW.model_copy(update={"basis": "forecast"}),), POINT),
                      ((ROW.model_copy(update={"key": "unadmitted"}),), "unadmitted")):
        approved = receipt(rows=rows)
        read.return_value = (approved,)
        link = need.ApprovedNeedLink(approved.evidence.revision_id, key)
        assert await need.resolve_approved_need_date(**args, link=link) is need.NeedDateMissing.UNAVAILABLE_MILESTONE
