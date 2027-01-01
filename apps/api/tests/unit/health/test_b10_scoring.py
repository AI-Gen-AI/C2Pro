"""TS-UD-HEALTH-B10-001: scored and honest-null ADR-036 evidence scenarios."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import (
    B10Inputs,
    BudgetComparison,
    ContractReview,
    ControlCheck,
    ControlOutcome,
    DatedEvidence,
    Deliverable,
    DeliverablesRegister,
    Milestone,
    MoneyEvidence,
    RevisionEvidence,
    ScheduleComparison,
)

DAY = date(2027, 4, 10)
CUTOFF = datetime(2027, 4, 1, tzinfo=UTC)
NEXT_UPDATE = CUTOFF + timedelta(days=1)


def ref(locator="Anexo A, página 2", *, observed_at=CUTOFF):
    return RevisionEvidence(revision_id=uuid4(), locator=locator, observed_at=observed_at)


def dated(day, locator):
    return DatedEvidence(date=day, source=ref(locator))


def schedule(days):
    return ScheduleComparison(
        approved_baseline=ref("Cronograma de referencia aprobado"),
        forecast_update_due_at=NEXT_UPDATE,
        milestones=(
            Milestone(
                id="completion",
                due=dated(DAY, "cláusula 20.1"),
                forecast=dated(DAY + timedelta(days=days), "Cronograma!A17"),
            ),
            Milestone(
                id="early",
                due=dated(DAY, "cláusula 20.2"),
                forecast=dated(DAY - timedelta(days=12), "Cronograma!A10"),
            ),
        ),
        inventory_complete=True,
        completion_milestone_id="completion",
    )


def budget(before, after, currency="EUR"):
    return BudgetComparison(
        contracted=MoneyEvidence(amount=Decimal(before), currency="EUR", source=ref("BoQ!F28")),
        forecast=MoneyEvidence(
            amount=Decimal(after), currency=currency, source=ref("Estimate!F21")
        ),
        forecast_update_due_at=NEXT_UPDATE,
        totals_complete=True,
        scope_reconciled=True,
        tax_basis_matches=True,
    )


@pytest.mark.parametrize(
    ("days", "score", "band"),
    [
        (-1, 100, "healthy"),
        (0, 100, "healthy"),
        (6, 80, "healthy"),
        (9, 70, "watch"),
        (12, 60, "watch"),
        (18, 40, "at_risk"),
        (30, 0, "critical"),
        (31, 0, "critical"),
    ],
)
def test_schedule_max_delay_is_not_offset(days, score, band):
    result = score_b10(B10Inputs(schedule=schedule(days)), cutoff=CUTOFF).schedule
    assert (result.score, result.band) == (score, band)
    assert result.inputs.model_dump(mode="json")["largest_delay_days"] == max(days, 0)
    assert (
        result.inputs.model_dump(mode="json")["milestones"][0]["forecast"]["source"]["locator"]
        == "Cronograma!A17"
    )


@pytest.mark.parametrize(
    ("forecast", "score", "band"),
    [
        (90, 100, "healthy"),
        (100, 100, "healthy"),
        (102, 80, "healthy"),
        (104, 60, "watch"),
        (106, 40, "at_risk"),
        (110, 0, "critical"),
        (115, 0, "critical"),
    ],
)
def test_cost_threshold_and_bands(forecast, score, band):
    result = score_b10(B10Inputs(cost=budget(100, forecast)), cutoff=CUTOFF).cost
    assert (result.score, result.band) == (score, band)
    assert Decimal(result.inputs.model_dump(mode="json")["deviation_amount"]) == Decimal(
        forecast - 100
    )


def test_cost_mismatch_null_without_currency_conversion():
    result = score_b10(B10Inputs(cost=budget(100, 115, "USD")), cutoff=CUTOFF).cost
    assert (result.score, result.band) == (None, "no_data")
    assert result.reason_text == "No comparable: monedas distintas"
    assert result.inputs.model_dump(mode="json")["forecast"]["currency"] == "USD"
    assert result.inputs.model_dump(mode="json")["deviation_amount"] is None


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"approved_baseline": None}, "schedule_baseline_missing"),
        ({"inventory_complete": False}, "milestone_evidence_incomplete"),
        ({"forecast_update_due_at": None}, "forecast_cadence_unknown"),
        ({"forecast_update_due_at": CUTOFF - timedelta(seconds=1)}, "forecast_expired"),
    ],
)
def test_schedule_null_retains_confirmed_delays(updates, reason):
    result = score_b10(
        B10Inputs(schedule=schedule(9).model_copy(update=updates)), cutoff=CUTOFF
    ).schedule
    assert result.score is None and result.reason_code == reason
    assert result.inputs.model_dump(mode="json")["largest_delay_days"] == 9


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"totals_complete": False}, "budget_total_incomplete"),
        ({"scope_reconciled": False}, "budget_scope_mismatch"),
        ({"tax_basis_matches": False}, "budget_tax_basis_mismatch"),
        ({"mixed_currencies": True}, "budget_currency_mismatch"),
        ({"forecast_update_due_at": None}, "forecast_cadence_unknown"),
        ({"forecast_update_due_at": CUTOFF - timedelta(seconds=1)}, "forecast_expired"),
    ],
)
def test_cost_fails_closed_for_incomplete_comparisons(updates, reason):
    result = score_b10(
        B10Inputs(cost=budget(100, 106).model_copy(update=updates)), cutoff=CUTOFF
    ).cost
    assert result.score is None and result.reason_code == reason
    assert result.reason_text
    assert result.inputs.model_dump(mode="json")["contracted"]["source"]["revision_id"]


def test_cost_zero_baseline_and_missing_forecast():
    assert (
        score_b10(B10Inputs(cost=budget(0, 20)), cutoff=CUTOFF).cost.reason_code
        == "contracted_total_not_positive"
    )
    inputs = budget(100, 20).model_copy(update={"forecast": None})
    assert (
        score_b10(B10Inputs(cost=inputs), cutoff=CUTOFF).cost.reason_code
        == "budget_forecast_missing"
    )


def deliverable(index, *, critical=False, late=False):
    return Deliverable(
        id=f"D{index}",
        critical=critical,
        due=dated(DAY, f"Matriz!D{index}"),
        forecast_acceptance=dated(DAY + timedelta(days=int(late)), f"Registro!E{index}"),
    )


def test_deliverables_critical_weight_then_cap():
    rows = (
        deliverable(1, critical=True, late=True),
        deliverable(2, critical=True),
        *(deliverable(index) for index in range(3, 7)),
    )
    inputs = DeliverablesRegister(
        baseline=ref("matriz aprobada"),
        acceptance_register=ref("registro validado"),
        forecast_update_due_at=NEXT_UPDATE,
        complete=True,
        deliverables=rows,
    )
    result = score_b10(B10Inputs(deliverables=inputs), cutoff=CUTOFF).deliverables
    assert (result.score, result.band) == (59, "at_risk")
    assert result.caps_applied[0].limit == 59
    assert result.inputs.model_dump(mode="json")["total_weight"] == 10
    assert result.inputs.model_dump(mode="json")["on_time_weight"] == 7
    assert result.inputs.model_dump(mode="json")["uncapped_score"] == 70


def test_actual_date_beats_forecast_only_when_known_at_cutoff():
    milestone = schedule(9).milestones[0]
    before_cutoff = DatedEvidence(date=CUTOFF.date(), source=ref("Acta 12"))
    after_cutoff = DatedEvidence(date=DAY, source=ref("Acta 13", observed_at=NEXT_UPDATE))
    for actual, expected in ((before_cutoff, 100), (after_cutoff, 70)):
        revised = milestone.model_copy(update={"actual": actual})
        inputs = B10Inputs(schedule=schedule(9).model_copy(update={"milestones": (revised,)}))
        assert score_b10(inputs, cutoff=CUTOFF).schedule.score == expected


def contract(failure="EPC-05", *, critical=True):
    applicable = {"EPC-01", "EPC-04", "EPC-05", "EPC-07", "EPC-12", "EPC-14"}
    revision = ref("Contrato EPC aprobado")
    return ContractReview(
        approved_contract=revision,
        controls=tuple(
            ControlCheck(
                id=key,
                critical=key == "EPC-07" or (key == "EPC-05" and critical),
                outcome=ControlOutcome.FAIL
                if key == failure
                else ControlOutcome.PASS
                if key in applicable
                else ControlOutcome.NOT_APPLICABLE,
                evidence=(revision.model_copy(update={"locator": f"Anexo: {key}"}),),
            )
            for key in sorted(EPC_CONTROL_DIMENSIONS)
        ),
    )


def test_contract_material_controls_and_cap_not_clause_count():
    inputs = contract()
    original = score_b10(B10Inputs(contract_v1=inputs), cutoff=CUTOFF).contract_v1
    failed = next(control for control in inputs.controls if control.id == "EPC-05")
    duplicate_citation = failed.model_copy(update={"evidence": failed.evidence + failed.evidence})
    changed = inputs.model_copy(
        update={
            "controls": tuple(
                duplicate_citation if control.id == failed.id else control
                for control in inputs.controls
            )
        }
    )
    result = score_b10(B10Inputs(contract_v1=changed), cutoff=CUTOFF).contract_v1
    assert (result.score, result.band) == (39, "critical")
    assert result.caps_applied[0].limit == 39
    assert (
        result.inputs.model_dump(mode="json")["uncapped_score"]
        == original.inputs.model_dump(mode="json")["uncapped_score"]
        == 70
    )


def test_contract_normal_failure_scores_without_cap():
    result = score_b10(B10Inputs(contract_v1=contract("EPC-01")), cutoff=CUTOFF).contract_v1
    assert (result.score, result.band, result.caps_applied) == (90, "healthy", ())


def test_contract_unknown_applicability_stays_null():
    inputs = contract()
    inputs = inputs.model_copy(update={"controls": inputs.controls[:-1]})
    result = score_b10(B10Inputs(contract_v1=inputs), cutoff=CUTOFF).contract_v1
    assert result.reason_code == "contract_controls_incomplete" and result.score is None
    assert "EPC-20" in result.inputs.model_dump(mode="json")["unknown_controls"]


def test_all_missing_inputs_are_actionable_and_serializable():
    report = score_b10(B10Inputs(), cutoff=CUTOFF)
    for key in ("schedule", "cost", "deliverables", "contract_v1"):
        card = report.model_dump(mode="json")[key]
        assert card["score"] is None and card["band"] == "no_data"
        assert card["reason_code"] and card["reason_text"] and card["inputs"]
        assert not card["caps_applied"]
        assert card["formula_version"] == "adr-036-pilot-v1"


def test_future_revision_is_not_retained_as_cutoff_evidence():
    future_source = ref("Futuro!F17", observed_at=NEXT_UPDATE)
    inputs = schedule(9)
    milestone = inputs.milestones[0]
    future = DatedEvidence(date=DAY + timedelta(days=9), source=future_source)
    report = score_b10(
        B10Inputs(
            schedule=inputs.model_copy(
                update={
                    "milestones": (milestone.model_copy(update={"forecast": future}),),
                }
            )
        ),
        cutoff=CUTOFF,
    )
    assert report.schedule.score is None
    assert report.schedule.inputs.milestones[0].forecast is None
    assert future_source.locator not in report.model_dump_json()


def test_read_side_expiration_does_not_mutate_historical_score_or_reset_cutoff():
    from src.health.application.b10_scoring import expire_snapshot_forecasts

    snapshot = score_b10(B10Inputs(schedule=schedule(9), cost=budget(100, 106)), cutoff=CUTOFF)
    at_boundary = expire_snapshot_forecasts(snapshot, now=NEXT_UPDATE)
    assert at_boundary is snapshot
    latest = expire_snapshot_forecasts(snapshot, now=NEXT_UPDATE + timedelta(seconds=1))
    assert latest.cutoff == CUTOFF
    assert latest.schedule.reason_code == latest.cost.reason_code == "forecast_expired"
    assert latest.schedule.score is latest.cost.score is None
    assert latest.cost.inputs.deviation_amount == Decimal(6)
    assert snapshot.schedule.score == 70 and snapshot.cost.score == 40


@pytest.mark.parametrize(
    ("critical_late", "normal_late", "expected", "band"),
    [(False, False, 100, "healthy"), (False, True, 75, "watch"), (True, True, 0, "critical")],
)
def test_deliverables_weight_and_bands_without_an_active_cap(
    critical_late, normal_late, expected, band
):
    register = DeliverablesRegister(
        baseline=ref("Matriz aprobada"),
        acceptance_register=ref("Registro validado"),
        forecast_update_due_at=NEXT_UPDATE,
        complete=True,
        deliverables=(
            deliverable(1, critical=True, late=critical_late),
            deliverable(2, late=normal_late),
        ),
    )
    card = score_b10(B10Inputs(deliverables=register), cutoff=CUTOFF).deliverables
    assert (card.score, card.band, card.caps_applied) == (expected, band, ())


def test_verified_absence_fails_and_proven_not_applicable_is_not_zero():
    inputs = contract()
    rows = tuple(
        check.model_copy(update={"outcome": ControlOutcome.VERIFIED_ABSENT})
        if check.id == "EPC-05"
        else check
        for check in inputs.controls
    )
    value = inputs.model_copy(update={"controls": rows})
    assert score_b10(B10Inputs(contract_v1=value), cutoff=CUTOFF).contract_v1.score == 39
    value = inputs.model_copy(
        update={
            "controls": tuple(
                check.model_copy(update={"outcome": ControlOutcome.NOT_APPLICABLE})
                for check in inputs.controls
            )
        }
    )
    register = DeliverablesRegister(
        baseline=ref("Matriz aprobada"),
        acceptance_register=ref("Acta"),
        complete=True,
        no_due_evidence=ref("Matriz, alcance sin entregables exigibles"),
    )
    report = score_b10(B10Inputs(contract_v1=value, deliverables=register), cutoff=CUTOFF)
    assert (
        report.contract_v1.score is None
        and report.contract_v1.reason_code == "contract_controls_none_apply"
    )
    assert (
        report.deliverables.score is None
        and report.deliverables.reason_code == "deliverables_none_due"
    )
