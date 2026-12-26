"""RED-first contract for C4 procurement milestone alerts (ADR-037 D7).

These tests pin the expected C4 domain behavior before implementation. Each test
is strict-xfail while C4 is pending and only accepts the explicit AssertionError
from the missing-API guard: unexpected ImportError, TypeError, or fixture errors
must fail the test instead of being hidden as XFAIL. Remove the marker for the
corresponding test only when its behavior is implemented and independently
verified.
"""

import importlib
import importlib.util
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from src.alerts.domain.contract_deadline import DeadlineStatus, DeadlineThresholds
from src.alerts.domain.deadline_schedule import DeadlineDisplayStatus
from src.alerts.domain.enums import AlertSeverity
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import B10Inputs

AS_OF = date(2027, 2, 10)
PACKAGE_ID = UUID(int=500)
FIRST_ID = UUID(int=501)
SECOND_ID = UUID(int=502)
THIRD_ID = UUID(int=503)
C4_PENDING = "C4 pendiente"


def _api():
    module_name = "src.procurement.domain.package_milestone_alerts"
    spec = importlib.util.find_spec(module_name)
    assert spec is not None, f"C4 pending: expected module {module_name} is absent"
    api = importlib.import_module(module_name)
    for symbol in (
        "PackageMilestone",
        "PackageMilestoneAlert",
        "evaluate_package_milestone_alerts",
    ):
        assert hasattr(api, symbol), f"C4 pending: expected {module_name}.{symbol} is absent"
    return api


def _milestone(api, **overrides):
    values = {
        "id": FIRST_ID,
        "package_id": PACKAGE_ID,
        "kind": "award",
        "title": "Adjudicación de bombas",
        "due_date": date(2027, 3, 1),
        "linked_milestone": "Suministro de bombas",
    }
    values.update(overrides)
    return api.PackageMilestone(**values)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_each_milestone_alert_uses_its_own_due_limit() -> None:
    api = _api()
    milestones = (
        _milestone(
            api,
            id=FIRST_ID,
            kind="request_offers",
            title="Solicitud de ofertas",
            due_date=AS_OF + timedelta(days=31),
            linked_milestone="Licitación de bombas",
        ),
        _milestone(
            api,
            id=SECOND_ID,
            kind="award",
            title="Adjudicación de bombas",
            due_date=AS_OF + timedelta(days=8),
            linked_milestone="Suministro de bombas",
        ),
        _milestone(
            api,
            id=THIRD_ID,
            kind="arrival",
            title="Llegada a obra de bombas",
            due_date=AS_OF + timedelta(days=2),
            linked_milestone="Montaje de bombas",
        ),
    )

    alerts = api.evaluate_package_milestone_alerts(
        milestones, as_of=AS_OF, thresholds=DeadlineThresholds()
    )
    by_id = {alert.id: alert for alert in alerts}

    assert len(alerts) == 3
    assert by_id[FIRST_ID].due_date == AS_OF + timedelta(days=31)
    assert by_id[FIRST_ID].severity is AlertSeverity.LOW
    assert by_id[FIRST_ID].linked_milestone == "Licitación de bombas"
    assert by_id[SECOND_ID].due_date == AS_OF + timedelta(days=8)
    assert by_id[SECOND_ID].severity is AlertSeverity.MEDIUM
    assert by_id[SECOND_ID].linked_milestone == "Suministro de bombas"
    assert by_id[THIRD_ID].due_date == AS_OF + timedelta(days=2)
    assert by_id[THIRD_ID].severity is AlertSeverity.HIGH
    assert by_id[THIRD_ID].linked_milestone == "Montaje de bombas"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_overdue_unfulfilled_milestone_is_critical_and_vencido_sin_confirmar() -> None:
    api = _api()
    cases = (
        (31, AlertSeverity.LOW, None),
        (30, AlertSeverity.MEDIUM, None),
        (8, AlertSeverity.MEDIUM, None),
        (7, AlertSeverity.HIGH, None),
        (1, AlertSeverity.HIGH, None),
        (0, AlertSeverity.CRITICAL, None),
        (-1, AlertSeverity.CRITICAL, DeadlineDisplayStatus.OVERDUE),
    )

    for offset, severity, display in cases:
        milestone = _milestone(
            api,
            due_date=AS_OF + timedelta(days=offset),
            linked_milestone=f"Hito con desvío {offset}",
        )
        [alert] = api.evaluate_package_milestone_alerts(
            (milestone,), as_of=AS_OF, thresholds=DeadlineThresholds()
        )

        assert alert.severity is severity, offset
        assert alert.closed is False, offset
        if display is DeadlineDisplayStatus.OVERDUE:
            assert alert.display_status is DeadlineDisplayStatus.OVERDUE
        else:
            assert alert.display_status is not DeadlineDisplayStatus.OVERDUE
            assert alert.display_status is not DeadlineDisplayStatus.COMPLETED


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_fulfilled_milestone_with_real_date_and_comment_closes_only_its_alert() -> None:
    api = _api()
    fulfilled = _milestone(
        api,
        id=FIRST_ID,
        kind="award",
        due_date=AS_OF + timedelta(days=2),
        manual_status=DeadlineStatus.COMPLETED,
        completed_on=AS_OF - timedelta(days=1),
        completion_comment="Adjudicación comunicada con acta de Compras.",
    )
    still_open = _milestone(
        api,
        id=SECOND_ID,
        kind="arrival",
        due_date=AS_OF - timedelta(days=1),
        linked_milestone="Llegada de bomba auxiliar",
    )

    alerts = api.evaluate_package_milestone_alerts(
        (fulfilled, still_open), as_of=AS_OF, thresholds=DeadlineThresholds()
    )
    by_id = {alert.id: alert for alert in alerts}

    assert by_id[FIRST_ID].closed is True
    assert by_id[FIRST_ID].display_status is DeadlineDisplayStatus.COMPLETED
    assert by_id[FIRST_ID].completed_on == AS_OF - timedelta(days=1)
    assert by_id[FIRST_ID].completion_comment == "Adjudicación comunicada con acta de Compras."
    assert by_id[SECOND_ID].closed is False
    assert by_id[SECOND_ID].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].completed_on is None
    assert by_id[SECOND_ID].completion_comment is None


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_recalculating_twice_reuses_stable_alert_identity_without_duplicates() -> None:
    api = _api()
    milestones = (
        _milestone(api, id=FIRST_ID, due_date=AS_OF - timedelta(days=2)),
        _milestone(
            api,
            id=SECOND_ID,
            kind="arrival",
            title="Llegada a obra",
            due_date=AS_OF + timedelta(days=4),
            linked_milestone="Montaje",
        ),
    )

    first = api.evaluate_package_milestone_alerts(
        milestones, as_of=AS_OF, thresholds=DeadlineThresholds()
    )
    second = api.evaluate_package_milestone_alerts(
        tuple(milestones), as_of=AS_OF, thresholds=DeadlineThresholds()
    )

    assert second == first
    assert len(second) == len({alert.id for alert in second}) == 2
    assert [alert.id for alert in second] == [FIRST_ID, SECOND_ID]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_procurement_milestone_alerts_do_not_change_health_scoring() -> None:
    api = _api()
    cutoff = datetime(2027, 2, 10, 12, 0, tzinfo=UTC)
    before = score_b10(B10Inputs(), cutoff=cutoff)

    alert = api.evaluate_package_milestone_alerts(
        (_milestone(api, due_date=AS_OF - timedelta(days=3)),),
        as_of=AS_OF,
        thresholds=DeadlineThresholds(),
    )

    after = score_b10(B10Inputs(), cutoff=cutoff)
    assert len(alert) == 1
    assert after == before


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=C4_PENDING)
def test_manual_status_never_lowers_milestone_severity() -> None:
    api = _api()
    milestones = (
        _milestone(
            api,
            id=FIRST_ID,
            due_date=AS_OF - timedelta(days=4),
            manual_status=DeadlineStatus.ON_TRACK,
        ),
        _milestone(
            api,
            id=SECOND_ID,
            kind="arrival",
            title="Llegada a obra",
            due_date=AS_OF + timedelta(days=4),
            manual_status=DeadlineStatus.ON_TRACK,
            linked_milestone="Montaje",
        ),
    )

    alerts = api.evaluate_package_milestone_alerts(
        milestones, as_of=AS_OF, thresholds=DeadlineThresholds()
    )
    by_id = {alert.id: alert for alert in alerts}

    assert by_id[FIRST_ID].severity is AlertSeverity.CRITICAL
    assert by_id[FIRST_ID].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].severity is AlertSeverity.HIGH
