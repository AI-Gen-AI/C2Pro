"""TS-UD-HEALTH-B10-004: exact checkpoint HTTP shapes, with test-only port adapters.

The payloads mirror the generated schemas at the fixture's pinned Git SHAs.
Authority and cadence come from a separate synthetic fixture, not from HTTP
status, matching confidence, analyst flags, or the existence of a spreadsheet.
These are application contract tests, not PostgreSQL, source ingestion or Gate 0 E2E.
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from src.health.adapters.b10_upstream_projection import (
    ApprovedMilestone,
    BudgetAuthority,
    ScheduleAuthority,
    SourceScope,
    project_budget_summary,
    project_schedule_deadlines,
)
from src.health.application.b10_scoring import B10ScoringService
from src.health.domain.b10 import DatedEvidence, RevisionEvidence
from tests.unit.health.test_b10_scoring import CUTOFF, NEXT_UPDATE

FIXTURE = json.loads((Path(__file__).parent / "fixtures/b10_source_contracts.json").read_text())
PROJECT = UUID("00000000-0000-4000-8000-000000000001")
TENANT = UUID("00000000-0000-4000-8000-000000000002")
APPROVED_SCHEDULE = UUID("00000000-0000-4000-8000-000000000003")
FORECAST_SCHEDULE = UUID("00000000-0000-4000-8000-000000000014")


def _ref(revision, locator):
    return RevisionEvidence(revision_id=revision, locator=locator, observed_at=CUTOFF)


class FixtureSchedule:
    def __init__(self, case, *, approved):
        self.payload = FIXTURE["deadlines"][case]
        self.approved = approved

    async def read_schedule(self, project_id, tenant_id, cutoff):
        assert (project_id, tenant_id, cutoff) == (PROJECT, TENANT, CUTOFF)
        scope = SourceScope(project_id=project_id, tenant_id=tenant_id)
        authority = None
        if self.approved:
            milestones = []
            for row in self.payload["items"]:
                evidence, match = row["evidence"], row["schedule_match"]
                # In the fixture only, the separate synthetic record validates
                # this exact activity. Production does not infer it from a match.
                forecast = (
                    DatedEvidence(
                        date=date.fromisoformat(match["planned_date"]),
                        source=_ref(FORECAST_SCHEDULE, f"Actividad {match['activity_id']}"),
                    )
                    if match
                    else None
                )
                milestones.append(
                    ApprovedMilestone(
                        deadline_id=row["id"],
                        contract_revision=_ref(
                            evidence["revision_id"], "Aprobación contractual sintética"
                        ),
                        forecast=forecast,
                        linked=bool(forecast),
                    )
                )
            authority = ScheduleAuthority(
                scope=scope,
                baseline=_ref(APPROVED_SCHEDULE, "Aprobación sintética temporal"),
                forecast_update_due_at=NEXT_UPDATE,
                completion_milestone_id=milestones[0].deadline_id,
                milestones=tuple(milestones),
                inventory_complete=True,
            )
        return project_schedule_deadlines(
            self.payload, scope=scope, authority=authority, cutoff=cutoff
        )


class FixtureBudget:
    def __init__(self, case, *, approved):
        self.payload = FIXTURE["budget"][case]
        self.approved = approved

    async def read_cost(self, project_id, tenant_id, cutoff):
        assert (project_id, tenant_id, cutoff) == (PROJECT, TENANT, CUTOFF)
        scope = SourceScope(project_id=project_id, tenant_id=tenant_id)

        def source_of(side):
            row = self.payload[side]
            return _ref(row["source"]["revision_id"], row["source"]["file"]) if row else None

        authority = BudgetAuthority(
            scope=scope,
            contracted_source=source_of("contracted"),
            forecast_source=source_of("forecast"),
            contracted_approved=self.approved,
            forecast_validated=self.approved,
            scope_reconciled=self.approved,
            tax_basis_matches=self.approved,
            forecast_update_due_at=NEXT_UPDATE if self.approved else None,
        )
        return project_budget_summary(self.payload, scope=scope, authority=authority, cutoff=cutoff)


@pytest.mark.asyncio
async def test_wire_shapes_pin_revision_locations_and_ignore_forecast_label_and_alert_severity():
    report = await B10ScoringService(
        schedule=FixtureSchedule("comparable", approved=True),
        cost=FixtureBudget("comparable", approved=True),
    ).evaluate(PROJECT, TENANT, CUTOFF)
    assert report.schedule.score == 70  # never 100 merely because manual status is on_track
    assert report.schedule.inputs.approved_baseline.revision_id == APPROVED_SCHEDULE
    assert report.schedule.inputs.milestones[0].forecast.source.revision_id == FORECAST_SCHEDULE
    assert report.cost.score == 40
    assert report.cost.inputs.lines[0].deviation_amount == Decimal(6)
    assert report.cost.inputs.lines[0].forecast.source.locator == "Presupuesto!F2"
    assert report.deliverables.score is None
    assert report.contract_v1.score is None


@pytest.mark.asyncio
async def test_upstream_status_is_not_contractual_authority():
    report = await B10ScoringService(
        schedule=FixtureSchedule("comparable", approved=False),
        cost=FixtureBudget("comparable", approved=False),
    ).evaluate(PROJECT, TENANT, CUTOFF)
    assert (report.schedule.score, report.schedule.reason_code) == (
        None,
        "schedule_baseline_missing",
    )
    assert (report.cost.score, report.cost.reason_code) == (None, "budget_contracted_missing")


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("partial", "budget_total_incomplete"),
        ("missing_forecast_total", "budget_forecast_missing"),
    ],
)
@pytest.mark.asyncio
async def test_source_gaps_keep_evidence_without_misleading_score(case, reason):
    report = await B10ScoringService(
        schedule=FixtureSchedule("incomplete", approved=True),
        cost=FixtureBudget(case, approved=True),
    ).evaluate(PROJECT, TENANT, CUTOFF)
    assert (report.schedule.score, report.schedule.reason_code) == (70, "schedule_scored")
    assert report.schedule.inputs.coverage == "partial"
    assert [m.exclusion_reason for m in report.schedule.inputs.milestones if m.exclusion_reason] == [
        "Plazo sin fecha fija: depende de un hito"
    ]
    assert report.schedule.inputs.largest_delay_days == 9
    assert (report.cost.score, report.cost.reason_code) == (None, reason)
    assert report.cost.inputs.deviation_amount is None
    assert report.cost.inputs.exclusions[0].locator == "Presupuesto!F4"
    assert report.cost.inputs.forecast_source.revision_id == UUID(
        "00000000-0000-4000-8000-000000000013"
    )


@pytest.mark.asyncio
async def test_original_gate0_budget_pins_total_but_cannot_stand_in_for_forecast():
    report = await B10ScoringService(
        cost=FixtureBudget("missing_forecast_gate0", approved=True),
    ).evaluate(PROJECT, TENANT, CUTOFF)
    assert report.cost.score is None
    assert report.cost.reason_code == "budget_forecast_missing"
    assert report.cost.inputs.contracted.amount == Decimal("15350000")
    assert report.cost.inputs.contracted_source.locator == "gate0_budget.xlsx"
    assert report.cost.inputs.forecast_source is None
    assert report.cost.inputs.deviation_amount is None
    assert report.cost.inputs.exclusions == ()
