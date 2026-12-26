"""Join the actual C2 domain contracts; no simulated HTTP data or persistence."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from src.alerts.domain.contract_deadline import DeadlineStatus
from src.alerts.domain.deadline_schedule import DeadlineDisplayStatus
from src.alerts.domain.enums import AlertSeverity
from src.procurement.application.package_alert_projection import (
    MilestoneUpdate,
    PackageAlertInput,
    project_package_alerts,
)
from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    PackageDeadlines,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_milestone_alerts import MilestoneKind
from src.procurement.domain.package_status_risk import ArrivalOrigin, PackageStatus, PlannedArrival
from src.procurement.domain.plan_buy_by import SupplyPath, confirmed_purchase_anchors, supply_buy_by
from src.procurement.domain.plan_projection import (
    PlanPackage,
    PurchaseBand,
    PurchasePolicy,
    project_purchase_plan,
)
from src.procurement.domain.plan_timing_confirmation import (
    ApprovedActivity,
    PlanTimingValues,
    TimingScope,
    confirm_timing,
    edit_timing,
)

AS_OF = date(2027, 2, 10)
NOW = datetime(2027, 2, 10, 12, tzinfo=UTC)
SCOPE = TimingScope(UUID(int=1), UUID(int=2), UUID(int=3))
POLICY = PurchasePolicy()
ACTIVITY = ApprovedActivity(
    SCOPE.tenant_id,
    SCOPE.project_id,
    UUID(int=4),
    UUID(int=5),
    UUID(int=6),
    UUID(int=7),
    "Montaje-01",
    "Plan!12",
    AS_OF + timedelta(days=21),
)


def _date(days: int) -> date:
    return AS_OF + timedelta(days=days)


def _confirmed(day: int | None = 16):
    draft = edit_timing(
        scope=SCOPE,
        previous=None,
        expected_version=0,
        values=PlanTimingValues(_date(day) if day is not None else None, 22, 16),
        approved_activity=ACTIVITY,
    )
    return confirm_timing(
        draft,
        expected_version=1,
        current_activity=ACTIVITY,
        authorized_editor_id=UUID(int=8),
        confirmed_at=NOW,
    )


def _limit(days: int) -> DeadlineValue:
    return DeadlineValue(
        _date(days), (TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "Ficha de Compras"),)
    )


def _input(*, days: int | None = 4, policy: PurchasePolicy = POLICY) -> PackageAlertInput:
    package = PlanPackage(
        id=SCOPE.package_id,
        reference="P-01",
        status=PackageStatus.IN_OFFERS,
        buy_by=_limit(days) if days is not None else None,
        lead_days=20,
        critical=False,
    )
    (row,) = project_purchase_plan((package,), as_of=AS_OF, policy=policy)
    return PackageAlertInput(row, _confirmed(), ACTIVITY, "Montaje")


def _project(*inputs: PackageAlertInput, policy: PurchasePolicy = POLICY):
    return project_package_alerts(
        inputs,
        tenant_id=SCOPE.tenant_id,
        project_id=SCOPE.project_id,
        as_of=AS_OF,
        policy=policy,
    )


@pytest.mark.parametrize("policy", [POLICY, PurchasePolicy(10, 30, 1)])
def test_compras_row_and_c4_alert_share_band_and_arrival_uses_confirmed_need_not_start(
    policy,
) -> None:
    item = _input(policy=policy)
    alerts = {alert.kind: alert for alert in _project(item, policy=policy)}
    assert set(alerts) == {MilestoneKind.BUY_BEFORE, MilestoneKind.ARRIVAL}
    assert alerts[MilestoneKind.BUY_BEFORE].band is item.row.band
    assert alerts[MilestoneKind.BUY_BEFORE].actionable is (item.row.band is PurchaseBand.TIGHT)
    arrival = alerts[MilestoneKind.ARRIVAL]
    assert arrival.due_date == _date(16) != ACTIVITY.approved_start
    assert arrival.deadline.sources[1].source_ref == f"{ACTIVITY.schedule_revision_id}:Plan!12"
    assert arrival.linked_milestone == "Montaje"
    assert arrival.arrival is None


def test_recalculation_replaces_old_dates_and_preserves_ids_without_duplicate_alerts() -> None:
    old = replace(
        _input(days=-2),
        arrival=PlannedArrival(_date(20), AS_OF, ArrivalOrigin.SUPPLIER_CONFIRMED, "Proveedor"),
    )
    confirmed = old.timing
    before = {alert.kind: alert for alert in _project(old)}
    updated_activity = replace(
        ACTIVITY, schedule_revision_id=UUID(int=80), approved_start=_date(21)
    )
    assert not _project(replace(old, current_activity=updated_activity))
    draft = edit_timing(
        scope=SCOPE,
        previous=confirmed,
        expected_version=confirmed.version,
        values=PlanTimingValues(_date(23), 21, 12),
        approved_activity=updated_activity,
    )
    assert not _project(replace(old, timing=draft, current_activity=updated_activity))
    refreshed = confirm_timing(
        draft,
        expected_version=draft.version,
        current_activity=updated_activity,
        authorized_editor_id=UUID(int=8),
        confirmed_at=NOW,
    )
    new = replace(
        _input(days=7), timing=refreshed, current_activity=updated_activity, arrival=old.arrival
    )
    after = {alert.kind: alert for alert in _project(new, new)}
    assert {kind: alert.id for kind, alert in after.items()} == {
        kind: alert.id for kind, alert in before.items()
    }
    assert before[MilestoneKind.BUY_BEFORE].severity is AlertSeverity.CRITICAL
    assert before[MilestoneKind.ARRIVAL].display_status is DeadlineDisplayStatus.SCHEDULE_RISK
    assert after[MilestoneKind.BUY_BEFORE].due_date == _date(7)
    assert after[MilestoneKind.ARRIVAL].due_date == _date(23)
    assert all(not alert.actionable for alert in after.values())


def test_purchase_closes_only_launch_and_actionable_arrival_respects_its_own_deadline() -> None:
    item = _input(days=-1)
    purchased = replace(item.row.package, status=PackageStatus.IN_TRANSIT, has_issue_evidence=True)
    (row,) = project_purchase_plan((purchased,), as_of=AS_OF, policy=POLICY)
    alerts = {
        alert.kind: alert
        for alert in _project(
            replace(
                item,
                row=row,
                timing=_confirmed(day=-2),
                tender_deadlines=PackageDeadlines(
                    award_by=_limit(-3), request_offers_by=_limit(-4)
                ),
                updates={
                    MilestoneKind.AWARD: MilestoneUpdate(
                        DeadlineStatus.COMPLETED, _date(-1), "Acta"
                    )
                },
            )
        )
    }
    assert alerts[MilestoneKind.BUY_BEFORE].closed
    assert alerts[MilestoneKind.AWARD].closed
    assert alerts[MilestoneKind.REQUEST_OFFERS].due_date == _date(-4)
    assert alerts[MilestoneKind.ARRIVAL].due_date == _date(-2)
    assert alerts[MilestoneKind.ARRIVAL].actionable


def test_missing_unapproved_and_out_of_scope_inputs_do_not_invent_dates() -> None:
    item = _input(days=None)
    assert _project(replace(item, timing=_confirmed(day=None))) == ()
    assert _project(replace(item, timing=None)) == ()
    assert _project(replace(item, timing=replace(item.timing, confirmed_at=None))) == ()
    assert (
        _project(replace(item, timing=replace(item.timing, confirmed_at=NOW + timedelta(days=1))))
        == ()
    )
    other_package = replace(item.timing, scope=replace(SCOPE, package_id=UUID(int=91)))
    with pytest.raises(ValueError, match="does not belong"):
        _project(replace(item, timing=other_package))


@pytest.mark.parametrize("transport", [True, False])
def test_real_buy_limit_and_lead_reused_from_c2_derivation(transport) -> None:
    item = _input(days=None)
    anchors = confirmed_purchase_anchors(item.timing, verified_current_activity=ACTIVITY)
    evidence = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "Duraciones confirmadas")
    calculation = supply_buy_by(
        SupplyPath(
            anchors.needed_on_site,
            ProcurementDuration(6, evidence),
            ProcurementDuration(3, evidence) if transport else None,
            ProcurementDuration(4, evidence),
        )
    )
    package = replace(item.row.package, buy_by=calculation.limit, lead_days=calculation.lead_days)
    (row,) = project_purchase_plan((package,), as_of=AS_OF, policy=POLICY)
    alerts = {alert.kind: alert for alert in _project(replace(item, row=row))}
    assert alerts[MilestoneKind.ARRIVAL].due_date == _date(16)
    if transport:
        assert alerts[MilestoneKind.BUY_BEFORE].due_date == _date(3)
        assert alerts[MilestoneKind.BUY_BEFORE].band is row.band is PurchaseBand.TIGHT
    else:
        assert calculation.missing_inputs == ("transport",)
        assert MilestoneKind.BUY_BEFORE not in alerts
