"""Resolve an explicitly linked purchase need against the scoped, approved schedule.

This only reads the exact approval receipt and its row. The caller must first
resolve the approved WBS node and its explicit need-milestone link, not a name
match, arbitrary request string, schedule forecast, or a package delivery date.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.health.adapters.b10_source_receipts import read_health_source_receipts
from src.health.domain.b10 import RevisionEvidence
from src.health.domain.source_approval import ScheduleBaselineUse
from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementTimingOrigin,
    TimingEvidence,
)


@dataclass(frozen=True, slots=True)
class ApprovedNeedLink:
    revision_id: UUID
    milestone_key: str

    def __post_init__(self) -> None:
        if not self.milestone_key or self.milestone_key != self.milestone_key.strip():
            raise ValueError("Need-on-site links require the exact nonblank approved milestone key")


class NeedDateMissing(StrEnum):
    NO_LINK = "no_link_to_need_milestone"
    NO_APPROVED_BASELINE = "no_approved_schedule_baseline"
    AMBIGUOUS_BASELINE = "ambiguous_approved_schedule_baseline"
    STALE_REVISION = "linked_schedule_revision_is_not_current"
    UNAVAILABLE_MILESTONE = "linked_need_milestone_unavailable"


@dataclass(frozen=True, slots=True)
class ApprovedNeedDate:
    value: date
    milestone_key: str
    row_locator: str
    approval: RevisionEvidence

    def on_site_input(self) -> OnSiteDate:
        # A reference to the exact source row; the separate typed approval is retained for the plan projection.
        return OnSiteDate(self.value, TimingEvidence(
            ProcurementTimingOrigin.APPROVED_SOURCE,
            f"{self.approval.revision_id}:{self.row_locator}",
        ))


async def resolve_approved_need_date(
    session: AsyncSession, *, tenant_id: UUID, project_id: UUID, cutoff: datetime, link: ApprovedNeedLink | None,
) -> ApprovedNeedDate | NeedDateMissing:
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("The schedule approval cutoff requires a timezone")
    if link is None:
        return NeedDateMissing.NO_LINK
    receipts = await read_health_source_receipts(session, tenant_id, project_id, cutoff)
    baselines = [r for r in receipts if r.source.family == "schedule" and isinstance(r.source.health_use, ScheduleBaselineUse)]
    if not baselines:
        return NeedDateMissing.NO_APPROVED_BASELINE
    if len(baselines) != 1:
        return NeedDateMissing.AMBIGUOUS_BASELINE
    (receipt,) = baselines
    if receipt.evidence.revision_id != link.revision_id:
        return NeedDateMissing.STALE_REVISION
    use = receipt.source.health_use
    assert isinstance(use, ScheduleBaselineUse)
    if not any(item.key == link.milestone_key for item in use.milestones):
        return NeedDateMissing.UNAVAILABLE_MILESTONE
    rows = [row for row in receipt.source.health_schedule_rows if row.key == link.milestone_key and row.basis == "reference"]
    if len(rows) != 1:
        return NeedDateMissing.UNAVAILABLE_MILESTONE
    (row,) = rows
    return ApprovedNeedDate(row.date, row.key, row.locator, receipt.evidence)
