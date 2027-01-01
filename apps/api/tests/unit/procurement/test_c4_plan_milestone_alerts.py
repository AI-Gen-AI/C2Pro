"""C4 alerts of the purchase plan, projected when the plan is read (ADR-037 D7).

The engine keeps its own battery (``test_c4_procurement_milestone_alerts_red.py``); this one
pins the projection the plan screen uses: which milestone the plan evidences, what it says
when a datum is missing, and the order the panel shows.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from src.alerts.domain.enums import AlertSeverity
from src.procurement.domain.package_milestone_alerts import (
    MISSING_LEAD_TIME,
    MilestoneBand,
    ProcurementBandConfig,
)
from src.procurement.domain.plan_milestone_alerts import (
    MISSING_CONFIRMED_LIMIT,
    PURCHASE_LIMIT,
    PURCHASE_LIMIT_TITLE,
    PlanMilestoneSource,
    band_config,
    plan_milestone_alerts,
)
from src.procurement.domain.plan_projection import PurchasePolicy

AS_OF = date(2027, 2, 10)
LATE_PACKAGE = UUID(int=601)
FAIR_PACKAGE = UUID(int=602)
OPEN_PACKAGE = UUID(int=603)
BOUGHT_PACKAGE = UUID(int=604)


def source(
    package_id: UUID, *, reference: str = "PKG-001", name: str = "Bombas",
    days: int | None = 30, lead_days: int | None = 40, purchased: bool | None = False,
    critical: bool = False,
) -> PlanMilestoneSource:
    return PlanMilestoneSource(
        package_id=package_id, reference=reference, name=name,
        limit=None if days is None else AS_OF + timedelta(days=days),
        lead_days=lead_days, purchased=purchased, critical=critical,
    )


def test_the_plan_only_evaluates_the_limit_it_evidences() -> None:
    alerts = plan_milestone_alerts((source(FAIR_PACKAGE, days=8),), as_of=AS_OF)

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.package_id == FAIR_PACKAGE
    assert alert.kind == PURCHASE_LIMIT
    assert alert.title == PURCHASE_LIMIT_TITLE
    assert alert.due_date == AS_OF + timedelta(days=8)
    assert alert.severity is AlertSeverity.HIGH
    assert alert.band is MilestoneBand.FAIR
    assert alert.missing_reason is None


def test_a_limit_outside_the_window_raises_no_alert() -> None:
    # plazo 40 -> ventana 10 días (25 %); con 30 días por delante está a tiempo.
    assert plan_milestone_alerts((source(OPEN_PACKAGE, days=30),), as_of=AS_OF) == ()


def test_a_passed_limit_that_is_not_purchased_is_critical() -> None:
    alerts = plan_milestone_alerts((source(LATE_PACKAGE, days=-1),), as_of=AS_OF)

    assert [(alert.severity, alert.band) for alert in alerts] == [
        (AlertSeverity.CRITICAL, MilestoneBand.LATE)
    ]


def test_a_purchased_package_raises_no_alert() -> None:
    alerts = plan_milestone_alerts((source(BOUGHT_PACKAGE, days=-5, purchased=True),), as_of=AS_OF)

    assert alerts == ()


def test_a_package_without_confirmed_limit_reports_the_missing_datum() -> None:
    alerts = plan_milestone_alerts((source(OPEN_PACKAGE, days=None),), as_of=AS_OF)

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.due_date is None
    assert alert.severity is AlertSeverity.MEDIUM
    assert alert.band is MilestoneBand.NO_EVIDENCE
    assert alert.missing_reason == MISSING_CONFIRMED_LIMIT


def test_a_package_without_lead_time_reports_its_own_gap() -> None:
    without_lead = plan_milestone_alerts((source(OPEN_PACKAGE, lead_days=None),), as_of=AS_OF)

    assert [(alert.severity, alert.band, alert.missing_reason) for alert in without_lead] == [
        (AlertSeverity.MEDIUM, MilestoneBand.NO_EVIDENCE, MISSING_LEAD_TIME)
    ]


def test_without_a_registered_purchase_state_the_package_is_not_purchased() -> None:
    """Regla de Dirección: sin estado registrado = no comprado, así que el plazo alerta igual."""

    without_state = plan_milestone_alerts((source(FAIR_PACKAGE, days=8, purchased=None),), as_of=AS_OF)

    assert [(alert.severity, alert.band) for alert in without_state] == [
        (AlertSeverity.HIGH, MilestoneBand.FAIR)
    ]
    assert without_state[0].missing_reason is None


def test_a_purchased_package_never_alerts_even_without_a_limit() -> None:
    for days in (None, -5, 2):
        alerts = plan_milestone_alerts((source(BOUGHT_PACKAGE, days=days, purchased=True),), as_of=AS_OF)
        assert alerts == (), days


def test_a_critical_package_widens_the_window_of_fair() -> None:
    """El mismo plazo es «Justo» en un paquete normal y «A tiempo» en uno crítico."""

    # 15 días con 40 de plazo: 25 % son 10 días (no alerta) y 50 % son 20 (sí alerta).
    standard = plan_milestone_alerts((source(FAIR_PACKAGE, days=15, lead_days=40),), as_of=AS_OF)
    critical = plan_milestone_alerts(
        (source(FAIR_PACKAGE, days=15, lead_days=40, critical=True),), as_of=AS_OF,
    )

    assert standard == ()
    assert [alert.severity for alert in critical] == [AlertSeverity.HIGH]


def test_the_panel_orders_by_severity_then_closest_date() -> None:
    alerts = plan_milestone_alerts((
        source(UUID(int=1), reference="PKG-B", days=None),
        source(UUID(int=2), reference="PKG-C", days=8),
        source(UUID(int=3), reference="PKG-A", days=-3),
        source(UUID(int=4), reference="PKG-D", days=2),
    ), as_of=AS_OF)

    assert [(alert.package_reference, alert.severity) for alert in alerts] == [
        ("PKG-A", AlertSeverity.CRITICAL),
        ("PKG-D", AlertSeverity.HIGH),
        ("PKG-C", AlertSeverity.HIGH),
        ("PKG-B", AlertSeverity.MEDIUM),
    ]


def test_recalculating_keeps_the_same_alert_per_package() -> None:
    sources = (source(FAIR_PACKAGE, days=8), source(LATE_PACKAGE, days=-1))

    first = plan_milestone_alerts(sources, as_of=AS_OF)
    second = plan_milestone_alerts(sources, as_of=AS_OF)

    assert first == second
    assert sorted(alert.package_id for alert in first) == [LATE_PACKAGE, FAIR_PACKAGE]


def test_the_same_package_twice_is_deduplicated_but_never_contradicted() -> None:
    identical = source(FAIR_PACKAGE, days=8)
    assert len(plan_milestone_alerts((identical, identical), as_of=AS_OF)) == 1

    with pytest.raises(ValueError, match="conflicting versions"):
        plan_milestone_alerts((identical, source(FAIR_PACKAGE, days=9)), as_of=AS_OF)


def test_the_bands_come_from_the_plan_policy() -> None:
    assert band_config(PurchasePolicy()) == ProcurementBandConfig(
        fair_pct=Decimal(25), critical_fair_pct=Decimal(50), min_days=3,
    )
    # Con la ventana por defecto (25 % de 40 = 10 días) 19 días por delante está a tiempo;
    # con una ventana del 50 % el mismo paquete ya es «Justo».
    wide = PurchasePolicy(standard_percent=50, critical_percent=50)
    assert plan_milestone_alerts((source(OPEN_PACKAGE, days=19),), as_of=AS_OF) == ()
    assert plan_milestone_alerts(
        (source(OPEN_PACKAGE, days=19),), as_of=AS_OF, policy=wide,
    )[0].severity is AlertSeverity.HIGH


def test_a_source_without_reference_or_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        PlanMilestoneSource(package_id=UUID(int=9), reference=" ", name="Bombas",
                            limit=AS_OF, lead_days=10, purchased=False)
