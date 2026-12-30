"""C4 alerts of the purchasing plan, calculated when the plan is read (ADR-037 D7).

The plan stores one verified limit per package, «comprar antes de». That is the only
milestone whose date the plan can evidence today: the request-offer and award dates need
their own durations, which are not stored yet, so this projection never invents them. A
package without a confirmed limit is shown as «sin evidencia» with the datum that is
missing, never with a date or a zero.

Bands, severity and alert identity come from ``package_milestone_alerts``; this module only
projects the plan onto that engine and orders the result for display. Health scoring and the
contractual deadlines of Phase 1 are untouched.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from src.alerts.domain.enums import AlertSeverity
from src.procurement.domain.package_milestone_alerts import (
    MilestoneBand,
    PackageMilestone,
    ProcurementBandConfig,
    evaluate_package_milestone_alerts,
)
from src.procurement.domain.plan_projection import PurchasePolicy

PURCHASE_LIMIT = "purchase_limit"
PURCHASE_LIMIT_TITLE = "Comprar antes de"
MISSING_CONFIRMED_LIMIT = "sin fecha límite confirmada del paquete"


@dataclass(frozen=True, slots=True)
class PlanMilestoneSource:
    """What the plan actually holds for one package, without assuming the rest."""

    package_id: UUID
    reference: str
    name: str
    # «Comprar antes de» confirmado y persistido; None cuando el plan no lo acredita.
    limit: date | None
    lead_days: int | None
    # None es «sin estado de compra registrado»: para Dirección eso es no comprado, así que
    # cuenta para el plazo y puede alertar. Lo comprado no alerta nunca.
    purchased: bool | None
    # Criticidad del paquete: ensancha la ventana de «Justo» sin cambiar la regla.
    critical: bool = False
    # El límite es una estimación de C2Pro: cuenta para el plazo, pero la alerta lo dice.
    limit_is_estimate: bool = False

    def __post_init__(self) -> None:
        if not self.reference.strip() or not self.name.strip():
            raise ValueError("a plan milestone source requires a package reference and name")
        if self.lead_days is not None and (type(self.lead_days) is not int or self.lead_days < 0):
            raise ValueError("lead_days requires a nonnegative integer")


@dataclass(frozen=True, slots=True)
class PlanMilestoneAlert:
    """One alert as the plan screen shows it; identity is the package, so it never duplicates."""

    package_id: UUID
    package_reference: str
    package_name: str
    kind: str
    title: str
    due_date: date | None
    severity: AlertSeverity
    band: MilestoneBand
    missing_reason: str | None = None
    # «estimado» cuando la fecha que dispara la alerta es una estimación, no una confirmación.
    is_estimate: bool = False


# La gravedad manda en el orden; dentro de ella, la fecha más próxima primero.
_SEVERITY_RANK = {
    AlertSeverity.CRITICAL: 0,
    AlertSeverity.HIGH: 1,
    AlertSeverity.MEDIUM: 2,
    AlertSeverity.LOW: 3,
}


def band_config(policy: PurchasePolicy) -> ProcurementBandConfig:
    """The proportional bands of the plan list, never a second copy of the percentages."""

    return ProcurementBandConfig(
        fair_pct=Decimal(policy.standard_percent),
        critical_fair_pct=Decimal(policy.critical_percent),
        min_days=policy.minimum_days,
    )


def _order(alert: PlanMilestoneAlert) -> tuple[int, date, str, str]:
    return (
        _SEVERITY_RANK[alert.severity],
        alert.due_date or date.max,
        alert.package_reference,
        str(alert.package_id),
    )


def plan_milestone_alerts(
    sources: Iterable[PlanMilestoneSource],
    *,
    as_of: date,
    policy: PurchasePolicy | None = None,
) -> tuple[PlanMilestoneAlert, ...]:
    """Alerts of every milestone the plan evidences, ordered by severity and date.

    Lo comprado no alerta nunca. Sin estado de compra registrado se evalúa como no comprado.
    «Sin evidencia» queda solo para el límite que no se puede calcular.
    """

    by_id: dict[UUID, PlanMilestoneSource] = {}
    evidence: list[PackageMilestone] = []
    missing: list[PlanMilestoneAlert] = []
    for source in sources:
        if source.package_id in by_id:
            if by_id[source.package_id] != source:
                raise ValueError("conflicting versions of a package in a single alert projection")
            continue
        by_id[source.package_id] = source
        if source.purchased is True:
            # Comprado no alerta nunca, tenga límite o no.
            continue
        if source.limit is None:
            missing.append(PlanMilestoneAlert(
                package_id=source.package_id, package_reference=source.reference,
                package_name=source.name, kind=PURCHASE_LIMIT, title=PURCHASE_LIMIT_TITLE,
                due_date=None, severity=AlertSeverity.MEDIUM, band=MilestoneBand.NO_EVIDENCE,
                missing_reason=MISSING_CONFIRMED_LIMIT, is_estimate=source.limit_is_estimate,
            ))
            continue
        evidence.append(PackageMilestone(
            # La identidad del hito es el paquete: recalcular reutiliza la misma alerta.
            id=source.package_id, package_id=source.package_id, kind=PURCHASE_LIMIT,
            title=PURCHASE_LIMIT_TITLE, due_date=source.limit,
            lead_time_days=source.lead_days,
            # Sin estado registrado se evalúa como no comprado (regla de Dirección).
            purchased=bool(source.purchased),
        ))
    config = band_config(policy or PurchasePolicy())
    evaluated = tuple(
        alert
        for milestone in evidence
        for alert in evaluate_package_milestone_alerts(
            [milestone], as_of=as_of, config=config, critical=by_id[milestone.package_id].critical,
        )
    )
    alerts = [
        PlanMilestoneAlert(
            package_id=alert.package_id,
            package_reference=by_id[alert.package_id].reference,
            package_name=by_id[alert.package_id].name,
            kind=PURCHASE_LIMIT,
            title=alert.title,
            due_date=alert.due_date,
            severity=alert.severity,
            band=alert.band,
            missing_reason=alert.missing_evidence_reason,
            is_estimate=by_id[alert.package_id].limit_is_estimate,
        )
        for alert in evaluated
    ]
    return tuple(sorted((*alerts, *missing), key=_order))
