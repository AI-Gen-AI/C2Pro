"""TS-UD-HEALTH-B10-005: source-shaped observations never silently acquire authority."""

from copy import deepcopy
from datetime import date
from decimal import Decimal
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
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import B10Inputs, DatedEvidence, RevisionEvidence
from tests.unit.health.test_b10_scoring import CUTOFF, NEXT_UPDATE
from tests.unit.health.test_b10_source_contracts import FIXTURE, PROJECT, TENANT

SCOPE = SourceScope(project_id=PROJECT, tenant_id=TENANT)


def revision(revision_id: UUID | str, locator: str, *, observed_at=CUTOFF) -> RevisionEvidence:
    return RevisionEvidence(revision_id=revision_id, locator=locator, observed_at=observed_at)


def test_matching_proposal_is_not_authority_but_a_validated_forecast_and_baseline_are():
    feed = deepcopy(FIXTURE["deadlines"]["comparable"])
    row = feed["items"][0]
    key = UUID(row["id"])
    assert (
        project_schedule_deadlines(feed, scope=SCOPE, authority=None, cutoff=CUTOFF).milestones
        == ()
    )
    contract = revision(row["evidence"]["revision_id"], "A - contractual")
    baseline = revision(UUID(int=25), "Línea base aprobada")
    bit = ApprovedMilestone(deadline_id=key, contract_revision=contract)
    authority = ScheduleAuthority(
        scope=SCOPE,
        baseline=baseline,
        completion_milestone_id=key,
        milestones=(bit,),
        inventory_complete=True,
        forecast_update_due_at=NEXT_UPDATE,
    )
    unaudited = project_schedule_deadlines(feed, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    assert score_b10(B10Inputs(schedule=unaudited), cutoff=CUTOFF).schedule.score is None
    if unaudited is not None:
        partial = score_b10(
            B10Inputs(schedule=unaudited), cutoff=CUTOFF
        ).schedule.inputs.milestones[0]
        assert partial.clause_reference is None
        assert partial.clause_reference_missing_reason == "clause_reference_missing"
        assert partial.activity_code is None
        assert partial.activity_code_missing_reason == "approved_activity_missing"
    forecast = DatedEvidence(date=date(2027, 4, 19), source=revision(UUID(int=26), "Activities!F2"))
    context = authority.model_copy(
        update={"milestones": (bit.model_copy(update={"forecast": forecast}),)}
    )
    # Observed proposals may disagree with the separately validated forecast.
    row["schedule_match"]["planned_date"] = "2027-04-05"
    audited = project_schedule_deadlines(feed, scope=SCOPE, authority=context, cutoff=CUTOFF)
    result = score_b10(B10Inputs(schedule=audited), cutoff=CUTOFF).schedule
    assert result.score == 70
    assert result.inputs.milestones[0].forecast.source.revision_id == UUID(int=26)


def test_new_unapproved_contract_revision_and_wrong_scope_cannot_displace_approved_a():
    feed = deepcopy(FIXTURE["deadlines"]["comparable"])
    a = feed["items"][0]
    key = UUID(a["id"])
    baseline = revision(UUID(int=25), "Línea base")
    forecast = DatedEvidence(date=date(2027, 4, 19), source=revision(UUID(int=26), "Activities!F2"))
    authority = ScheduleAuthority(
        scope=SCOPE,
        baseline=baseline,
        completion_milestone_id=key,
        forecast_update_due_at=NEXT_UPDATE,
        inventory_complete=True,
        milestones=(
            ApprovedMilestone(
                deadline_id=key,
                contract_revision=revision(a["evidence"]["revision_id"], "A"),
                forecast=forecast,
            ),
        ),
    )
    c = deepcopy(a)
    c["id"] = str(UUID(int=27))
    c["evidence"]["revision_id"] = str(UUID(int=28))
    c["due_date"] = "2027-04-23"
    final = project_schedule_deadlines(
        {"items": [c, a]}, scope=SCOPE, authority=authority, cutoff=CUTOFF
    )
    assert score_b10(B10Inputs(schedule=final), cutoff=CUTOFF).schedule.score == 70
    missing_a = project_schedule_deadlines(
        {"items": [c]}, scope=SCOPE, authority=authority, cutoff=CUTOFF
    )
    assert score_b10(B10Inputs(schedule=missing_a), cutoff=CUTOFF).schedule.score is None
    wrong = SCOPE.model_copy(update={"tenant_id": UUID(int=999)})
    assert project_schedule_deadlines(feed, scope=wrong, authority=authority, cutoff=CUTOFF) is None


def _budget_context(case, *, approved=True):
    payload = deepcopy(FIXTURE["budget"][case])

    def pin(side):
        ref = payload[side]["source"] if payload[side] else None
        return revision(ref["revision_id"], ref["file"]) if ref else None

    return payload, BudgetAuthority(
        scope=SCOPE,
        contracted_source=pin("contracted"),
        forecast_source=pin("forecast"),
        contracted_approved=approved,
        forecast_validated=approved,
        scope_reconciled=approved,
        tax_basis_matches=approved,
        forecast_update_due_at=NEXT_UPDATE,
    )


def test_budget_comparable_with_approval_and_scope_uses_exact_money_and_pinned_evidence():
    payload, authority = _budget_context("comparable")
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.score == 40
    assert result.inputs.lines[0].deviation_amount == Decimal(6)
    assert result.inputs.lines[0].item_code == payload["top_deviations"][0]["item_code"]
    assert result.inputs.lines[0].forecast.source.locator == "Presupuesto!F2"
    # Approval stays attached to its revision if a different file is selected.
    payload["forecast"]["source"]["revision_id"] = str(UUID(int=27))
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    assert (
        score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost.reason_code
        == "budget_forecast_missing"
    )
    payload["project_id"] = str(UUID(int=19))
    assert project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF) is None


def test_budget_partial_and_missing_are_distinct_and_cannot_leak_a_score():
    for case, reason in (
        ("partial", "budget_total_incomplete"),
        ("missing_forecast_total", "budget_forecast_missing"),
        ("missing_forecast_gate0", "budget_forecast_missing"),
    ):
        payload, authority = _budget_context(case)
        value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
        result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
        assert result.score is None and result.reason_code == reason
        assert result.inputs.deviation_amount is None
        assert bool(result.inputs.exclusions) is (case != "missing_forecast_gate0")
    payload, authority = _budget_context("comparable", approved=False)
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    assert (
        score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost.reason_code
        == "budget_contracted_missing"
    )


def test_budget_partial_contracted_and_identical_revision_do_not_become_comparable():
    payload, context = _budget_context("partial")
    payload["contracted"], payload["forecast"] = payload["forecast"], payload["contracted"]
    context = context.model_copy(
        update={
            "contracted_source": context.forecast_source,
            "forecast_source": context.contracted_source,
        }
    )
    value = project_budget_summary(payload, scope=SCOPE, authority=context, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.score is None and result.reason_code == "budget_total_incomplete"
    assert result.inputs.exclusions[0].side == "contracted"
    payload, context = _budget_context("comparable")
    payload["forecast"] = deepcopy(payload["contracted"])
    context = context.model_copy(update={"forecast_source": context.contracted_source})
    value = project_budget_summary(payload, scope=SCOPE, authority=context, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.score is None and result.reason_code == "budget_forecast_missing"


def test_malformed_or_duplicate_wire_rows_fail_closed():
    assert (
        project_schedule_deadlines({"items": [{}]}, scope=SCOPE, authority=None, cutoff=CUTOFF)
        is None
    )
    assert (
        project_schedule_deadlines({"items": []}, scope=SCOPE, authority=None, cutoff=CUTOFF)
        is None
    )
    assert (
        project_budget_summary(
            {"project_id": str(PROJECT)}, scope=SCOPE, authority=None, cutoff=CUTOFF
        )
        is None
    )
    payload, authority = _budget_context("comparable")
    payload["reason"] = "mixed_currencies"
    payload["status"] = "not_comparable"
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.reason_code == "budget_currency_mismatch" and result.score is None
    feed = deepcopy(FIXTURE["deadlines"]["comparable"])
    row = feed["items"][0]
    key = UUID(row["id"])
    contract = revision(row["evidence"]["revision_id"], "A aprobada")
    duplicate = {"items": [row, row]}
    schedule_authority = ScheduleAuthority(
        scope=SCOPE,
        baseline=revision(UUID(int=23), "Baseline aprobada"),
        milestones=(ApprovedMilestone(deadline_id=key, contract_revision=contract),),
        inventory_complete=True,
    )
    assert not project_schedule_deadlines(
        duplicate, scope=SCOPE, authority=schedule_authority, cutoff=CUTOFF
    ).inventory_complete


def test_full_budget_audit_is_not_limited_to_the_summary_top_ten():
    from src.health.adapters.b10_upstream_projection import BudgetLineInventory, BudgetSourceLine

    payload, authority = _budget_context("comparable")
    revisions = (authority.contracted_source.revision_id, authority.forecast_source.revision_id)
    payload["contracted"]["total"]["amount"] = "120"
    payload["forecast"]["total"]["amount"] = "127.2"
    payload["contracted"]["line_count"] = payload["forecast"]["line_count"] = 12
    payload["top_deviations"] = []
    inventory = BudgetLineInventory(
        contracted_revision=revisions[0],
        forecast_revision=revisions[1],
        contracted=tuple(
            BudgetSourceLine(
                item_code=str(i), amount=Decimal(10), currency="EUR", locator=f"BoQ!F{i + 2}"
            )
            for i in range(12)
        ),
        forecast=tuple(
            BudgetSourceLine(
                item_code=str(i),
                amount=Decimal("10.6"),
                currency="EUR",
                locator=f"Estimate!F{i + 2}",
            )
            for i in range(12)
        ),
    )
    value = project_budget_summary(
        payload, scope=SCOPE, authority=authority, cutoff=CUTOFF, inventory=inventory
    )
    audit = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert audit.score == 40 and len(audit.inputs.lines) == 12
    assert all(line.deviation_amount == Decimal("0.6") for line in audit.inputs.lines)
    wrong_revision = inventory.model_copy(update={"forecast_revision": UUID(int=222)})
    for invalid in (
        None,
        wrong_revision,
        inventory.model_copy(update={"forecast": inventory.forecast[:-1]}),
    ):
        value = project_budget_summary(
            payload, scope=SCOPE, authority=authority, cutoff=CUTOFF, inventory=invalid
        )
        audit = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
        assert audit.score is None and audit.reason_code == "budget_total_incomplete"


def test_partial_cannot_promote_observed_subtotal_even_if_mislabeled_as_official_total():
    payload, authority = _budget_context("partial")
    subtotal = payload["forecast"]["totals_by_currency"][0]
    payload["forecast"]["total"] = subtotal
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.score is None and result.reason_code == "budget_total_incomplete"
    assert result.inputs.forecast is None
    assert result.inputs.deviation_amount is None
    assert result.inputs.exclusions[0].locator == "Presupuesto!F4"


@pytest.mark.parametrize("side", ["contracted", "forecast"])
def test_source_partial_flag_alone_cannot_publish_a_total_or_score(side):
    payload, authority = _budget_context("comparable")
    payload[side]["is_partial"] = True
    assert payload[side]["exclusions"] == []
    assert payload[side]["total"] is not None
    value = project_budget_summary(payload, scope=SCOPE, authority=authority, cutoff=CUTOFF)
    result = score_b10(B10Inputs(cost=value), cutoff=CUTOFF).cost
    assert result.score is None and result.reason_code == "budget_total_incomplete"
    assert getattr(result.inputs, side) is None
    assert result.inputs.deviation_amount is None
