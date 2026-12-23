"""Compose tenant-scoped B10 observations with exact version approvals."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.adapters.persistence.contract_deadlines import DeadlineRow, list_deadlines
from src.budget_forecast.repository import BudgetForecastRepository
from src.budget_forecast.summary import BudgetSnapshot, BudgetSourceRef, SourceLine, summarize
from src.health.adapters.b10_source_receipts import (
    UseReceipt,
    contract_receipt,
    read_health_source_receipts,
)
from src.health.adapters.b10_upstream_projection import (
    ApprovedMilestone,
    BudgetAuthority,
    BudgetLineInventory,
    BudgetSourceLine,
    ScheduleAuthority,
    SourceScope,
    project_budget_summary,
    project_schedule_deadlines,
)
from src.health.application.b10_scoring import B10ScoringService
from src.health.domain.b10 import (
    BudgetComparison,
    DatedEvidence,
    RevisionEvidence,
    ScheduleComparison,
)
from src.health.domain.source_approval import (
    BudgetForecastUse,
    ContractedBudgetUse,
    ScheduleBaselineUse,
    ScheduleForecastUse,
)


def _one(items: list[UseReceipt]) -> UseReceipt | None:
    return items[0] if len(items) == 1 else None


def _quote(value: str) -> str:
    return " ".join(value.casefold().split())


def _line_inventory(before: BudgetSnapshot, after: BudgetSnapshot) -> BudgetLineInventory | None:
    if len(before.lines) > 10_000 or len(after.lines) > 10_000:
        return None

    def lines(snapshot: BudgetSnapshot) -> tuple[BudgetSourceLine, ...]:
        return tuple(
            BudgetSourceLine(
                item_code=r.item_code, amount=r.amount, currency=r.currency, locator=r.locator
            )
            for r in snapshot.lines
        )

    return BudgetLineInventory(
        contracted_revision=before.source.revision_id,
        forecast_revision=after.source.revision_id,
        contracted=lines(before),
        forecast=lines(after),
    )


class IntegratedHealthObservations:
    """Current scoped rows and immutable approval receipts in the writer transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def read_schedule(
        self, project_id: UUID, tenant_id: UUID, cutoff: datetime
    ) -> ScheduleComparison | None:
        session = self._session
        scope = SourceScope(project_id=project_id, tenant_id=tenant_id)
        rows = await list_deadlines(session, tenant_id, project_id)
        if not rows:
            return None
        items = [
            {
                "id": row["id"],
                "title": row["title"].strip() or None,
                "due_date": row["due_date"],
                "unresolved_reason": row["unresolved_reason"],
                "evidence": {k: row[k] for k in ("revision_id", "clause_id", "page", "page_end")},
            }
            for row in rows
        ]
        receipts = await read_health_source_receipts(session, tenant_id, project_id, cutoff)
        baseline = _one(
            [r for r in receipts if isinstance(r.source.health_use, ScheduleBaselineUse)]
        )
        authority: ScheduleAuthority | None = None
        if baseline is not None and isinstance(
            use := baseline.source.health_use, ScheduleBaselineUse
        ):
            scoped = [row for row in rows if row["document_id"] == use.contract_document_id]
            revision_ids = {row["revision_id"] for row in scoped}
            if len(revision_ids) == 1:
                contract = await contract_receipt(
                    session, tenant_id, project_id, next(iter(revision_ids)), cutoff
                )
                if contract is not None:
                    authority = await self._schedule_authority(
                        scope, baseline, use, contract, rows, scoped, receipts
                    )
        return project_schedule_deadlines(
            {"items": items}, scope=scope, authority=authority, cutoff=cutoff
        )

    async def _schedule_authority(
        self,
        scope: SourceScope,
        baseline: UseReceipt,
        use: ScheduleBaselineUse,
        contract: RevisionEvidence,
        rows: list[DeadlineRow],
        scoped: list[DeadlineRow],
        receipts: tuple[UseReceipt, ...],
    ) -> ScheduleAuthority:
        forecast = _one(
            [
                r
                for r in receipts
                if isinstance(fu := r.source.health_use, ScheduleForecastUse)
                and fu.baseline_revision_id == baseline.evidence.revision_id
            ]
        )
        approved_dates = (
            {r.key: r for r in forecast.source.health_schedule_rows} if forecast else {}
        )
        expiry = (
            forecast.source.health_use.valid_until
            if forecast and isinstance(forecast.source.health_use, ScheduleForecastUse)
            else None
        )
        clause_ids = list({row["clause_id"] for row in scoped})
        codes = dict(
            (
                await self._session.execute(
                    text("""
            SELECT id, clause_code FROM public.clauses
            WHERE tenant_id=:t AND project_id=:p AND id=ANY(CAST(:ids AS uuid[]))
        """),
                    {"t": scope.tenant_id, "p": scope.project_id, "ids": clause_ids},
                )
            )
            .tuples()
            .all()
        )
        milestones = []
        completion = None
        matched_ids = set()
        for link in use.milestones:
            matching = [
                row
                for row in scoped
                if codes.get(row["clause_id"]) == link.clause_code
                and _quote(link.quote_contains) in _quote(row["quote"])
            ]
            if len(matching) != 1 or matching[0]["id"] in matched_ids:
                continue
            row = matching[0]
            matched_ids.add(row["id"])
            if link.completion:
                completion = row["id"]
            prediction = approved_dates.get(link.key)
            evidence = (
                DatedEvidence(
                    date=prediction.date,
                    source=forecast.evidence.model_copy(update={"locator": prediction.locator}),
                )
                if forecast and prediction
                else None
            )
            milestones.append(
                ApprovedMilestone(
                    deadline_id=row["id"],
                    contract_revision=contract,
                    clause_code=link.clause_code,
                    activity_code=prediction.key if prediction else None,
                    forecast=evidence if prediction and prediction.basis == "forecast" else None,
                    actual=evidence if prediction and prediction.basis == "actual" else None,
                )
            )
        # Any canonical contractual deadline outside the approved link set remains a blocker.
        return ScheduleAuthority(
            scope=scope,
            baseline=baseline.evidence,
            forecast_update_due_at=expiry,
            completion_milestone_id=completion,
            milestones=tuple(milestones),
            inventory_complete=len(matched_ids) == len(rows) == len(use.milestones),
        )

    async def read_cost(
        self, project_id: UUID, tenant_id: UUID, cutoff: datetime
    ) -> BudgetComparison | None:
        budget = BudgetForecastRepository(self._session, tenant_id, project_id)
        scope = SourceScope(project_id=project_id, tenant_id=tenant_id)
        receipts = await read_health_source_receipts(self._session, tenant_id, project_id, cutoff)
        candidates = []
        for receipt in receipts:
            use = receipt.source.health_use
            if isinstance(use, ContractedBudgetUse) and await contract_receipt(
                self._session, tenant_id, project_id, use.contract_revision_id, cutoff
            ):
                candidates.append(receipt)
        base = _one(candidates)
        if base is None:
            # An editor selection remains a diagnostic only. Approved comparisons
            # read the immutable parsed bytes sealed in the actual approval instead.
            selected = await budget.snapshots(selected_by_cutoff=cutoff)
            if not selected:
                return None
            return project_budget_summary(
                summarize(
                    project_id, selected.get("contracted"), selected.get("forecast")
                ).model_dump(),
                scope=scope,
                authority=None,
                cutoff=cutoff,
            )
        base_use = base.source.health_use
        assert isinstance(base_use, ContractedBudgetUse)
        pred = _one(
            [
                r
                for r in receipts
                if isinstance(fu := r.source.health_use, BudgetForecastUse)
                and fu.contracted_revision_id == base.evidence.revision_id
            ]
        )
        forecast_use = pred.source.health_use if pred else None
        before, after = _budget_from_receipt(base), _budget_from_receipt(pred)
        authority = BudgetAuthority(
            scope=scope,
            contracted_source=base.evidence,
            forecast_source=pred.evidence if pred else None,
            contracted_approved=before is not None,
            forecast_validated=after is not None,
            scope_reconciled=isinstance(forecast_use, BudgetForecastUse)
            and base_use.scope_key == forecast_use.scope_key,
            tax_basis_matches=isinstance(forecast_use, BudgetForecastUse)
            and base_use.tax_basis == forecast_use.tax_basis,
            forecast_update_due_at=forecast_use.valid_until
            if isinstance(forecast_use, BudgetForecastUse)
            else None,
        )
        return project_budget_summary(
            summarize(project_id, before, after).model_dump(),
            scope=scope,
            authority=authority,
            cutoff=cutoff,
            inventory=_line_inventory(before, after) if before and after else None,
        )


def _budget_from_receipt(receipt: UseReceipt | None) -> BudgetSnapshot | None:
    if receipt is None or not receipt.source.health_budget_filename:
        return None
    return BudgetSnapshot(
        source=BudgetSourceRef(
            document_id=receipt.document_id,
            revision_id=receipt.evidence.revision_id,
            file=receipt.source.health_budget_filename,
            format="xlsx",
        ),
        lines=[SourceLine(**row.model_dump()) for row in receipt.source.health_budget_rows],
        exclusions=list(receipt.source.health_budget_exclusions),
    )


def integrated_b10_scoring(session: AsyncSession) -> B10ScoringService:
    observations = IntegratedHealthObservations(session)
    return B10ScoringService(schedule=observations, cost=observations)
