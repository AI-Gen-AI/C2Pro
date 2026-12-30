"""RED-first contract for C4 procurement milestone alerts (ADR-037 D7).

Pending state is expressed by ``C4Pending``, raised **only** by the
missing-API guard (``require_c4_api``). The ``pending_c4`` decorator turns that
one exception into XFAIL; an ``AssertionError`` coming from behaviour, a
fixture, or an unexpected ``TypeError``/``ImportError`` is never converted, so
it fails the test. When a case starts passing, the decorator fails it on
purpose (strict XPASS): the marker is removed together with the implementation
of that case.

Bands (published instruction ``c4-bandas-proporcionales-20261226`` and
ADR-037 D7): for a package that is **not yet purchased** and whose
"comprar antes de" limit has not passed, the remaining days are strictly
smaller than ``max(min_days, pct x plazo)``. Defaults: 25 %, 50 % for critical
packages, ``min_days`` 3 in both. Equality with the window is **not** "Justo".
The day of the limit is still "Justo"; "Tarde" starts the day after.

Severity, closed by Dirección on 27/12 at 21:17:

* "Justo" -> HIGH;
* "Tarde" -> CRITICAL;
* "Sin evidencia" -> MEDIUM, carrying the reason for the missing datum;
* "A tiempo" and "Comprado" -> no alert at all.

The contractual day bands (``DeadlineThresholds``) stay in Phase 1, on the
on-site date check and in Health. This battery does **not** extrapolate them to
every milestone: ``test_contract_bands_are_not_applied_to_every_milestone``
pins that a long lead time is judged by its own window, not by the contractual
days.
"""

from __future__ import annotations

import functools
import importlib
import importlib.util
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

import pytest

from src.alerts.domain.contract_deadline import DeadlineStatus, DeadlineThresholds
from src.alerts.domain.deadline_schedule import DeadlineDisplayStatus
from src.alerts.domain.enums import AlertSeverity
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import B10Inputs

if TYPE_CHECKING:  # pragma: no cover - typing only, module is absent while C4 is pending
    from src.procurement.domain.package_milestone_alerts import (
        PackageMilestone,
        ProcurementBandConfig,
    )

MODULE_NAME = "src.procurement.domain.package_milestone_alerts"
REQUIRED_SYMBOLS = (
    "MilestoneBand",
    "PackageMilestone",
    "PackageMilestoneAlert",
    "ProcurementBandConfig",
    "evaluate_package_milestone_alerts",
)

AS_OF = date(2027, 2, 10)
PACKAGE_ID = UUID(int=500)
FIRST_ID = UUID(int=501)
SECOND_ID = UUID(int=502)
THIRD_ID = UUID(int=503)
C4_PENDING = "C4 pendiente"

_F = TypeVar("_F", bound=Callable[..., Any])


class C4Pending(RuntimeError):
    """Raised only while the C4 procurement module or its API is still absent."""


def require_c4_api() -> Any:
    """Return the C4 module, or raise ``C4Pending`` when it is not there yet."""

    spec = importlib.util.find_spec(MODULE_NAME)
    if spec is None:
        raise C4Pending(f"{C4_PENDING}: falta el módulo {MODULE_NAME}")
    api = importlib.import_module(MODULE_NAME)
    missing = [symbol for symbol in REQUIRED_SYMBOLS if not hasattr(api, symbol)]
    if missing:
        raise C4Pending(f"{C4_PENDING}: faltan símbolos {missing} en {MODULE_NAME}")
    return api


def pending_c4(test: _F) -> _F:
    """Mark a case pending only while the C4 guard is what stops it."""

    @functools.wraps(test)
    def run(*args: Any, **kwargs: Any) -> None:
        try:
            test(*args, **kwargs)
        except C4Pending as exc:
            pytest.xfail(str(exc))
        else:
            pytest.fail(
                "C4 ya implementado: retira pending_c4 de este caso y demuestra PASS real",
                pytrace=False,
            )

    return run  # type: ignore[return-value]


def _milestone(api: Any, **overrides: Any) -> PackageMilestone:
    values: dict[str, Any] = {
        "id": FIRST_ID,
        "package_id": PACKAGE_ID,
        "kind": "award",
        "title": "Adjudicación de bombas",
        "due_date": date(2027, 3, 1),
        "linked_milestone": "Suministro de bombas",
        "lead_time_days": 40,
        "purchased": False,
    }
    values.update(overrides)
    return api.PackageMilestone(**values)


def _config(api: Any, **overrides: Any) -> ProcurementBandConfig:
    values: dict[str, Any] = {
        "fair_pct": Decimal(25),
        "critical_fair_pct": Decimal(50),
        "min_days": 3,
    }
    values.update(overrides)
    return api.ProcurementBandConfig(**values)


def _evaluate(api: Any, milestones: tuple[PackageMilestone, ...], **kwargs: Any) -> Any:
    kwargs.setdefault("config", _config(api))
    return api.evaluate_package_milestone_alerts(milestones, as_of=AS_OF, **kwargs)


def test_each_milestone_alert_uses_its_own_due_limit() -> None:
    api = require_c4_api()
    milestones = (
        _milestone(
            api,
            id=FIRST_ID,
            kind="request_offers",
            title="Solicitud de ofertas",
            due_date=AS_OF + timedelta(days=30),
            linked_milestone="Licitación de bombas",
            lead_time_days=40,
        ),
        _milestone(
            api,
            id=SECOND_ID,
            kind="award",
            title="Adjudicación de bombas",
            due_date=AS_OF + timedelta(days=8),
            linked_milestone="Suministro de bombas",
            lead_time_days=40,
        ),
        _milestone(
            api,
            id=THIRD_ID,
            kind="arrival",
            title="Llegada a obra de bombas",
            due_date=AS_OF + timedelta(days=2),
            linked_milestone="Montaje de bombas",
            lead_time_days=40,
        ),
    )

    alerts = _evaluate(api, milestones)
    by_id = {alert.id: alert for alert in alerts}

    assert len(alerts) == 2
    assert FIRST_ID not in by_id
    assert by_id[SECOND_ID].due_date == AS_OF + timedelta(days=8)
    assert by_id[SECOND_ID].linked_milestone == "Suministro de bombas"
    assert by_id[SECOND_ID].severity is AlertSeverity.HIGH
    assert by_id[THIRD_ID].due_date == AS_OF + timedelta(days=2)
    assert by_id[THIRD_ID].linked_milestone == "Montaje de bombas"
    assert by_id[THIRD_ID].severity is AlertSeverity.HIGH


def test_fair_window_uses_maximum_of_minimum_days_and_percentage() -> None:
    api = require_c4_api()
    # plazo 100 -> 25 % = 25 días de ventana; min_days 3 no manda.
    window = (
        (100, 25, False),
        (100, 24, True),
        # plazo 8 -> 25 % = 2 días, pero min_days 3 manda.
        (8, 3, False),
        (8, 2, True),
    )

    for lead_time_days, remaining_days, fair in window:
        milestone = _milestone(
            api,
            due_date=AS_OF + timedelta(days=remaining_days),
            lead_time_days=lead_time_days,
            linked_milestone=f"Hito a {remaining_days} días con plazo {lead_time_days}",
        )
        alerts = _evaluate(api, (milestone,))

        if fair:
            [alert] = alerts
            assert alert.severity is AlertSeverity.HIGH, (lead_time_days, remaining_days)
            assert alert.closed is False
            assert alert.display_status is not DeadlineDisplayStatus.OVERDUE
        else:
            assert len(alerts) == 0, (lead_time_days, remaining_days)


def test_equality_with_the_window_is_not_fair() -> None:
    api = require_c4_api()
    # plazo 40 -> ventana 10 días con 25 %. Igualdad: a tiempo, sin alerta.
    milestone = _milestone(api, due_date=AS_OF + timedelta(days=10), lead_time_days=40)

    assert len(_evaluate(api, (milestone,))) == 0


def test_the_day_of_the_limit_is_fair_and_the_next_day_is_late() -> None:
    api = require_c4_api()
    limit_day = _milestone(api, id=FIRST_ID, due_date=AS_OF, lead_time_days=40)
    late = _milestone(api, id=SECOND_ID, due_date=AS_OF - timedelta(days=1), lead_time_days=40)

    alerts = _evaluate(api, (limit_day, late))
    by_id = {alert.id: alert for alert in alerts}

    assert len(alerts) == 2
    assert by_id[FIRST_ID].severity is AlertSeverity.HIGH
    assert by_id[FIRST_ID].display_status is not DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].severity is AlertSeverity.CRITICAL
    assert by_id[SECOND_ID].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].closed is False


def test_project_configuration_changes_the_window() -> None:
    api = require_c4_api()
    milestone = _milestone(api, due_date=AS_OF + timedelta(days=30), lead_time_days=100)

    assert len(_evaluate(api, (milestone,))) == 0
    [with_project_policy] = _evaluate(
        api, (milestone,), config=_config(api, fair_pct=Decimal(40), min_days=5)
    )

    assert with_project_policy.severity is AlertSeverity.HIGH


def test_critical_packages_use_the_wider_percentage() -> None:
    api = require_c4_api()
    milestone = _milestone(api, due_date=AS_OF + timedelta(days=15), lead_time_days=40)

    assert len(_evaluate(api, (milestone,))) == 0
    [critical] = _evaluate(api, (milestone,), critical=True)

    assert critical.severity is AlertSeverity.HIGH


def test_purchased_package_does_not_fire_the_late_alert() -> None:
    api = require_c4_api()
    purchased = _milestone(
        api,
        id=FIRST_ID,
        due_date=AS_OF - timedelta(days=5),
        lead_time_days=40,
        purchased=True,
        purchased_on=AS_OF - timedelta(days=6),
    )
    not_purchased = _milestone(
        api, id=SECOND_ID, due_date=AS_OF - timedelta(days=5), lead_time_days=40, purchased=False
    )

    alerts = _evaluate(api, (purchased, not_purchased))
    by_id = {alert.id: alert for alert in alerts}

    assert len(alerts) == 1
    assert FIRST_ID not in by_id
    assert by_id[SECOND_ID].severity is AlertSeverity.CRITICAL


def test_missing_evidence_is_not_labelled_on_time() -> None:
    api = require_c4_api()
    without_lead_time = _milestone(api, id=FIRST_ID, lead_time_days=None)

    alerts = _evaluate(api, (without_lead_time,))

    assert len(alerts) == 1
    assert alerts[0].severity is AlertSeverity.MEDIUM
    assert alerts[0].missing_evidence_reason


def test_without_a_registered_purchase_state_the_milestone_is_evaluated_by_date() -> None:
    """Regla de Dirección: sin estado registrado se cuenta como no comprado, no como sin evidencia."""

    api = require_c4_api()
    # Ocho días para un plazo de cuarenta: dentro de la ventana del 25 %, así que es «Justo».
    without_purchase_state = _milestone(
        api, id=SECOND_ID, purchased=None, due_date=date(2027, 2, 18),
    )

    alerts = _evaluate(api, (without_purchase_state,))

    assert len(alerts) == 1
    assert alerts[0].severity is AlertSeverity.HIGH
    assert alerts[0].missing_evidence_reason is None


def test_contract_bands_are_not_applied_to_every_milestone() -> None:
    api = require_c4_api()
    # 20 días restantes con plazo 120: las bandas contractuales dirían MEDIUM
    # (<= 30 días), pero la ventana del paquete es 30 días y aquí manda ella.
    milestone = _milestone(api, due_date=AS_OF + timedelta(days=20), lead_time_days=120)

    assert DeadlineThresholds().medium_days == 30
    [alert] = _evaluate(api, (milestone,))

    assert alert.severity is AlertSeverity.HIGH
    assert alert.severity is not AlertSeverity.MEDIUM


def test_fulfilled_milestone_with_real_date_and_comment_closes_only_its_alert() -> None:
    api = require_c4_api()
    fulfilled = _milestone(
        api,
        id=FIRST_ID,
        kind="award",
        due_date=AS_OF + timedelta(days=2),
        lead_time_days=40,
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
        lead_time_days=40,
    )

    alerts = _evaluate(api, (fulfilled, still_open))
    by_id = {alert.id: alert for alert in alerts}

    assert by_id[FIRST_ID].closed is True
    assert by_id[FIRST_ID].display_status is DeadlineDisplayStatus.COMPLETED
    assert by_id[FIRST_ID].completed_on == AS_OF - timedelta(days=1)
    assert by_id[FIRST_ID].completion_comment == "Adjudicación comunicada con acta de Compras."
    assert by_id[SECOND_ID].closed is False
    assert by_id[SECOND_ID].severity is AlertSeverity.CRITICAL
    assert by_id[SECOND_ID].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].completed_on is None
    assert by_id[SECOND_ID].completion_comment is None


def test_recalculating_twice_reuses_stable_alert_identity_without_duplicates() -> None:
    api = require_c4_api()
    milestones = (
        _milestone(api, id=FIRST_ID, due_date=AS_OF - timedelta(days=2), lead_time_days=40),
        _milestone(
            api,
            id=SECOND_ID,
            kind="arrival",
            title="Llegada a obra",
            due_date=AS_OF + timedelta(days=4),
            linked_milestone="Montaje",
            lead_time_days=40,
        ),
    )

    first = _evaluate(api, milestones)
    second = _evaluate(api, tuple(milestones))

    assert second == first
    assert len(second) == len({alert.id for alert in second}) == 2
    assert [alert.id for alert in second] == [FIRST_ID, SECOND_ID]


def test_procurement_milestone_alerts_do_not_change_health_scoring() -> None:
    api = require_c4_api()
    cutoff = datetime(2027, 2, 10, 12, 0, tzinfo=UTC)
    before = score_b10(B10Inputs(), cutoff=cutoff)

    alerts = _evaluate(
        api, (_milestone(api, due_date=AS_OF - timedelta(days=3), lead_time_days=40),)
    )

    after = score_b10(B10Inputs(), cutoff=cutoff)
    assert len(alerts) == 1
    assert after == before


def test_manual_status_never_lowers_milestone_severity() -> None:
    api = require_c4_api()
    milestones = (
        _milestone(
            api,
            id=FIRST_ID,
            due_date=AS_OF - timedelta(days=4),
            lead_time_days=40,
            manual_status=DeadlineStatus.ON_TRACK,
        ),
        _milestone(
            api,
            id=SECOND_ID,
            kind="arrival",
            title="Llegada a obra",
            due_date=AS_OF + timedelta(days=4),
            lead_time_days=40,
            manual_status=DeadlineStatus.ON_TRACK,
            linked_milestone="Montaje",
        ),
    )

    alerts = _evaluate(api, milestones)
    by_id = {alert.id: alert for alert in alerts}

    assert by_id[FIRST_ID].severity is AlertSeverity.CRITICAL
    assert by_id[FIRST_ID].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_id[SECOND_ID].severity is AlertSeverity.HIGH
