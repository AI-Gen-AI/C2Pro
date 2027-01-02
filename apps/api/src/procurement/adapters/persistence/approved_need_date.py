"""Resolve an explicitly linked purchase need against the scoped, approved schedule.

The procurement entry point joins two distinct approvals: the exact S7 human
row-to-WBS link and the approved baseline receipt that authorizes the date.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.application.canonical_structured_wbs_links import (
    ReadStructuredWBSLinksService,
    StructuredRowReader,
    StructuredWBSLinkError,
)
from src.health.adapters.b10_source_receipts import UseReceipt, read_health_source_receipts
from src.health.domain.b10 import RevisionEvidence
from src.health.domain.source_approval import ScheduleBaselineUse
from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementTimingOrigin,
    TimingEvidence,
)


class NeedDateMissing(StrEnum):
    NO_LINK = "no_link_to_need_milestone"
    NO_APPROVED_BASELINE = "no_approved_schedule_baseline"
    AMBIGUOUS_BASELINE = "ambiguous_approved_schedule_baseline"
    STALE_REVISION = "linked_schedule_revision_is_not_current"
    UNAVAILABLE_MILESTONE = "linked_need_milestone_unavailable"
    UNVERIFIED_LINK = "need_milestone_link_not_current_or_not_authorized"
    AMBIGUOUS_MILESTONE = "linked_need_milestone_ambiguous"


@dataclass(frozen=True, slots=True)
class NeedLinkEvidence:
    event_id: UUID
    document_id: UUID
    wbs_baseline_id: UUID
    wbs_node_id: UUID
    approved_at: datetime
    cutoff: datetime


@dataclass(frozen=True, slots=True)
class ApprovedNeedDate:
    value: date
    milestone_key: str
    row_locator: str
    approval: RevisionEvidence
    link_evidence: NeedLinkEvidence

    def on_site_input(self) -> OnSiteDate:
        # A reference to the exact source row; the separate typed approval is retained for the plan projection.
        return OnSiteDate(self.value, TimingEvidence(
            ProcurementTimingOrigin.APPROVED_SOURCE,
            (f"{self.approval.revision_id}:{self.row_locator}:"
             f"{self.link_evidence.event_id}:{self.approval.locator}"),
        ))


def _at_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def schedule_baselines(receipts: tuple[UseReceipt, ...]) -> list[UseReceipt]:
    """Los recibos aprobados con papel de línea base de cronograma."""

    return [r for r in receipts if r.source.family == "schedule" and isinstance(r.source.health_use, ScheduleBaselineUse)]


async def resolve_linked_approved_need_date(
    session: AsyncSession, *, reader: StructuredRowReader, tenant_id: UUID, project_id: UUID,
    wbs_node_id: UUID, link_event_id: UUID | None, cutoff: datetime,
) -> ApprovedNeedDate | NeedDateMissing:
    """Read a current date at cutoff, not historical authority or a future guarantee.

    Consumption that must be atomic must occur in this transaction. The S7
    reader takes the project lock (which serializes WBS apply and structured
    trust writers); the receipt query also pins the still-active artifacts.
    No event ID from a caller carries authority by itself.
    """
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("The schedule approval cutoff requires a timezone")
    if link_event_id is None:
        return NeedDateMissing.NO_LINK
    try:
        links = await ReadStructuredWBSLinksService(session, reader).list(
            tenant_id=tenant_id, project_id=project_id, limit=1, event_id=link_event_id,
        )
    except StructuredWBSLinkError:
        return NeedDateMissing.UNVERIFIED_LINK
    if not links:
        return NeedDateMissing.UNVERIFIED_LINK
    (link,) = links
    if (
        link.family != "schedule" or link.state != "CURRENT" or link.wbs_node_id != wbs_node_id
        or link.wbs_baseline_id is None or link.source_document_id is None
        or _at_utc(link.approved_at) > cutoff
    ):
        return NeedDateMissing.UNVERIFIED_LINK
    receipts = schedule_baselines(await read_health_source_receipts(
        session, tenant_id, project_id, cutoff, lock_artifacts=True,
    ))
    if not receipts:
        return NeedDateMissing.NO_APPROVED_BASELINE
    if len(receipts) != 1:
        return NeedDateMissing.AMBIGUOUS_BASELINE
    (receipt,) = receipts
    if (
        receipt.document_id != link.source_document_id
        or receipt.evidence.revision_id != link.source_revision_id
        or receipt.source.blob_sha256 != link.source_blob_hash
    ):
        return NeedDateMissing.STALE_REVISION
    use = receipt.source.health_use
    assert isinstance(use, ScheduleBaselineUse)
    keys = {item.key for item in use.milestones}
    reference_rows = [row for row in receipt.source.health_schedule_rows if row.basis == "reference"]
    rows = [row for row in reference_rows if row.locator == link.source_locator]
    if not rows:
        return NeedDateMissing.UNAVAILABLE_MILESTONE
    if len(rows) > 1 or sum(row.key == rows[0].key for row in reference_rows) > 1:
        return NeedDateMissing.AMBIGUOUS_MILESTONE
    (row,) = rows
    if row.key not in keys or link.verified_start_date is None:
        return NeedDateMissing.UNAVAILABLE_MILESTONE
    return ApprovedNeedDate(link.verified_start_date, row.key, row.locator, receipt.evidence, NeedLinkEvidence(
        event_id=link.event_id, document_id=link.source_document_id, wbs_baseline_id=link.wbs_baseline_id,
        wbs_node_id=wbs_node_id, approved_at=_at_utc(link.approved_at), cutoff=cutoff.astimezone(UTC),
    ))
