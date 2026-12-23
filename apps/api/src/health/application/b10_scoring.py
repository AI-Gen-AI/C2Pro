"""TS-UD-HEALTH-B10-001: score trusted project inputs without touching the v0 composite."""

from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.health.domain.b10 import (
    CONTROL_CATALOG_VERSION,
    PILOT_THRESHOLDS,
    RELATIVE_MILESTONE_REASON,
    AppliedCap,
    AppliedCapCode,
    B10Band,
    B10Dimension,
    B10Inputs,
    B10Reason,
    B10Report,
    BudgetComparison,
    ContractAudit,
    ContractReview,
    ControlOutcome,
    CostAudit,
    DatedEvidence,
    DeliverablesAudit,
    DeliverablesRegister,
    PilotThresholds,
    RevisionEvidence,
    ScheduleAudit,
    ScheduleComparison,
    unique_ids,
)
from src.health.domain.b10 import (
    BuyerReferenceMissingReason as MissingReference,
)
from src.health.ports.b10_sources import (
    ContractSource,
    CostSource,
    DeliverablesSource,
    ScheduleSource,
)

_REASONS: dict[B10Reason, str] = {
    B10Reason.SNAPSHOT_NOT_ASSESSED: "Genera una evaluación actual para ver las nuevas dimensiones de Salud.",
    B10Reason.SCHEDULE_MISSING: "Sube un cronograma con fechas de fin por hito.",
    B10Reason.SCHEDULE_BASELINE_MISSING: "Aprueba la revisión de referencia del cronograma.",
    B10Reason.MILESTONE_EVIDENCE_INCOMPLETE: "Vincula todos los hitos contractuales, incluido el fin, y verifica sus fechas.",
    B10Reason.FORECAST_CADENCE_UNKNOWN: "Registra cuándo debe actualizarse la previsión.",
    B10Reason.FORECAST_EXPIRED: "Previsión caducada. Valida una actualización de la previsión.",
    B10Reason.BUDGET_CONTRACTED_MISSING: "Selecciona el presupuesto contratado aprobado con su total.",
    B10Reason.BUDGET_FORECAST_MISSING: "Sube una previsión de cierre validada con su total.",
    B10Reason.BUDGET_TOTAL_INCOMPLETE: "Revisa los totales y las exclusiones, y vuelve a subir una revisión completa.",
    B10Reason.BUDGET_SCOPE_MISMATCH: "Concilia el alcance del presupuesto contratado y de la previsión.",
    B10Reason.BUDGET_TAX_BASIS_MISMATCH: "Usa el mismo criterio de impuestos en los dos presupuestos.",
    B10Reason.BUDGET_CURRENCY_MISMATCH: "No comparable: monedas distintas",
    B10Reason.CONTRACTED_TOTAL_NOT_POSITIVE: "Comprueba el presupuesto contratado: el total debe ser mayor que cero.",
    B10Reason.DELIVERABLES_MISSING: "Incorpora la matriz contractual y el registro de aceptación de entregables.",
    B10Reason.DELIVERABLES_EVIDENCE_INCOMPLETE: "Completa los vínculos y verifica las fechas de aceptación de los entregables.",
    B10Reason.DELIVERABLES_NONE_DUE: "No aplica: la matriz aprobada acredita que no hay entregables exigibles.",
    B10Reason.CONTRACT_MISSING: "Aprueba la revisión contractual que se va a evaluar.",
    B10Reason.CONTRACT_CONTROLS_INCOMPLETE: "Revisa los controles pendientes y aporta su cláusula, anexo o evidencia de ausencia.",
    B10Reason.CONTRACT_CONTROLS_NONE_APPLY: "No aplica: la revisión acredita que no hay controles aplicables.",
    B10Reason.SCHEDULE_SCORED: "La puntuación refleja el mayor retraso de los hitos contractuales.",
    B10Reason.COST_SCORED: "La puntuación refleja el sobrecoste previsto respecto al presupuesto contratado.",
    B10Reason.DELIVERABLES_SCORED: "La puntuación refleja el peso de los entregables con aceptación en plazo.",
    B10Reason.CONTRACT_SCORED: "La puntuación refleja el peso de los controles contractuales que se cumplen.",
}


def _band(score: Fraction | None) -> B10Band:
    if score is None:
        return B10Band.NO_DATA
    if score >= 80:
        return B10Band.HEALTHY
    if score >= 60:
        return B10Band.WATCH
    if score >= 40:
        return B10Band.AT_RISK
    return B10Band.CRITICAL


_Audit = TypeVar("_Audit", ScheduleAudit, CostAudit, DeliverablesAudit, ContractAudit)


def _dimension(
    model: type[_Audit],
    inputs: dict[str, Any],
    reason: B10Reason,
    score: Fraction | None = None,
    cap: AppliedCap | None = None,
) -> B10Dimension[_Audit]:
    return B10Dimension(
        score=float(score) if score is not None else None,
        band=_band(score),
        reason_code=reason,
        reason_text=_REASONS[reason],
        inputs=model.model_validate(inputs),
        caps_applied=(cap,) if cap is not None else (),
        confidence="verified" if score is not None else "insufficient",
    )


def _audit_data(value: BaseModel, cutoff: datetime) -> dict[str, Any]:
    """Serialize only evidence physically available as of the report cut-off."""

    def prune(node: Any) -> Any:
        if isinstance(node, list):
            items = [prune(item) for item in node]
            return [item for item in items if item is not None]
        if not isinstance(node, dict):
            return node
        seen = node.get("observed_at")
        if seen is not None and datetime.fromisoformat(seen) > cutoff:
            return None
        values = {key: prune(item) for key, item in node.items()}
        if any(key in node and values[key] is None for key in ("source", "original")):
            return None
        return values

    return dict(prune(value.model_dump(mode="json")))


def _available(evidence: RevisionEvidence | None, cutoff: datetime) -> bool:
    return evidence is not None and evidence.observed_at <= cutoff


def _current_date(value: DatedEvidence | None, cutoff: datetime) -> DatedEvidence | None:
    return value if value is not None and _available(value.source, cutoff) else None


def _acceptance(
    actual: DatedEvidence | None, forecast: DatedEvidence | None, cutoff: datetime
) -> tuple[DatedEvidence | None, str | None]:
    observed = _current_date(actual, cutoff)
    if observed is not None and observed.date <= cutoff.date():
        return observed, "actual"
    prediction = _current_date(forecast, cutoff)
    return (prediction, "forecast") if prediction is not None else (None, None)


def _stale(update_due: datetime | None, cutoff: datetime) -> B10Reason | None:
    if update_due is None:
        return B10Reason.FORECAST_CADENCE_UNKNOWN
    return B10Reason.FORECAST_EXPIRED if cutoff > update_due else None


def _schedule(
    value: ScheduleComparison | None, cutoff: datetime, settings: PilotThresholds
) -> B10Dimension[ScheduleAudit]:
    inputs: dict[str, Any] = {"delay_threshold_days": settings.schedule_delay_days}
    if value is None:
        return _dimension(ScheduleAudit, inputs, B10Reason.SCHEDULE_MISSING)
    inputs.update(_audit_data(value, cutoff))
    rows = inputs["milestones"]
    delays = []
    using_forecast = False
    excluded: set[str] = set()
    for item, row in zip(value.milestones, rows, strict=True):
        due = _current_date(item.due, cutoff)
        if item.due is None and _available(item.relative_contract_source, cutoff):
            excluded.add(item.id)
            row.update(
                {
                    "exclusion_reason": RELATIVE_MILESTONE_REASON,
                    "actual": None,
                    "forecast": None,
                    "activity_code": None,
                    "activity_code_missing_reason": MissingReference.ACTIVITY_NOT_APPLICABLE,
                }
            )
            continue
        prediction, basis = _acceptance(item.actual, item.forecast, cutoff)
        delay = (
            max(0, (prediction.date - due.date).days)
            if item.linked and due and prediction
            else None
        )
        if due is None:
            row.update(
                milestone_title=None,
                milestone_title_missing_reason=MissingReference.CONTRACT_REFERENCE_UNVERIFIED,
                clause_reference=None,
                clause_reference_missing_reason=MissingReference.CONTRACT_REFERENCE_UNVERIFIED,
            )
        if prediction is None or due is None:
            row.update(
                activity_code=None,
                activity_code_missing_reason=(
                    MissingReference.APPROVED_ACTIVITY_MISSING
                    if due
                    else MissingReference.CONTRACT_REFERENCE_UNVERIFIED
                ),
            )
        row.update({"comparison_basis": basis, "delay_days": delay})
        using_forecast |= basis == "forecast"
        if delay is not None:
            delays.append(delay)
    largest = max(delays, default=None)
    inputs["largest_delay_days"] = largest
    ids = [item.id for item in value.milestones]
    if not _available(value.approved_baseline, cutoff):
        return _dimension(ScheduleAudit, inputs, B10Reason.SCHEDULE_BASELINE_MISSING)
    fixed = set(ids) - excluded
    if (
        largest is None
        or not value.inventory_complete
        or len(delays) != len(fixed)
        or value.completion_milestone_id not in fixed
        or not unique_ids(ids)
    ):
        return _dimension(ScheduleAudit, inputs, B10Reason.MILESTONE_EVIDENCE_INCOMPLETE)
    inputs["coverage"] = "partial" if excluded else "complete"
    outdated = _stale(value.forecast_update_due_at, cutoff) if using_forecast else None
    if outdated:
        return _dimension(ScheduleAudit, inputs, outdated)
    score = max(Fraction(0), 100 * (1 - Fraction(largest, settings.schedule_delay_days)))
    return _dimension(ScheduleAudit, inputs, B10Reason.SCHEDULE_SCORED, score)


def _cost(
    value: BudgetComparison | None, cutoff: datetime, settings: PilotThresholds
) -> B10Dimension[CostAudit]:
    inputs: dict[str, Any] = {
        "overrun_threshold": str(settings.cost_overrun),
        "deviation_amount": None,
    }
    if value is None:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_CONTRACTED_MISSING)
    inputs.update(_audit_data(value, cutoff))
    before, after = value.contracted, value.forecast
    if value.mixed_currencies:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_CURRENCY_MISMATCH)
    if value.partial:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_TOTAL_INCOMPLETE)
    if before is None or not _available(before.source, cutoff):
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_CONTRACTED_MISSING)
    if after is None or not _available(after.source, cutoff):
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_FORECAST_MISSING)
    if before.currency != after.currency:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_CURRENCY_MISMATCH)
    if not value.totals_complete:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_TOTAL_INCOMPLETE)
    if not value.scope_reconciled:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_SCOPE_MISMATCH)
    if not value.tax_basis_matches:
        return _dimension(CostAudit, inputs, B10Reason.BUDGET_TAX_BASIS_MISMATCH)
    if before.amount <= 0:
        return _dimension(CostAudit, inputs, B10Reason.CONTRACTED_TOTAL_NOT_POSITIVE)
    difference = after.amount - before.amount
    deviation = (Fraction(after.amount) - Fraction(before.amount)) / Fraction(before.amount)
    inputs.update(
        {
            "deviation_amount": str(difference),
            "deviation_ratio": Decimal(deviation.numerator) / Decimal(deviation.denominator),
            "currency": before.currency,
        }
    )
    for line, row in zip(value.lines, inputs["lines"], strict=True):
        a, b = line.contracted, line.forecast
        row["deviation_amount"] = (
            str(b.amount - a.amount)
            if a
            and b
            and a.currency == b.currency == before.currency
            and _available(a.source, cutoff)
            and _available(b.source, cutoff)
            else None
        )
    if outdated := _stale(value.forecast_update_due_at, cutoff):
        return _dimension(CostAudit, inputs, outdated)
    score = max(
        Fraction(0), 100 * (1 - max(Fraction(0), deviation) / Fraction(settings.cost_overrun))
    )
    return _dimension(CostAudit, inputs, B10Reason.COST_SCORED, score)


def _deliverables(
    value: DeliverablesRegister | None, cutoff: datetime, settings: PilotThresholds
) -> B10Dimension[DeliverablesAudit]:
    inputs: dict[str, Any] = {
        "critical_weight": settings.critical_weight,
        "normal_weight": settings.normal_weight,
        "critical_late_cap": settings.late_critical_deliverable_cap,
    }
    if value is None:
        return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_MISSING)
    inputs.update(_audit_data(value, cutoff))
    if (
        not value.complete
        or not _available(value.baseline, cutoff)
        or not _available(value.acceptance_register, cutoff)
    ):
        return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_EVIDENCE_INCOMPLETE)
    if not value.deliverables and _available(value.no_due_evidence, cutoff):
        return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_NONE_DUE)
    if not value.deliverables or not unique_ids([item.id for item in value.deliverables]):
        return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_EVIDENCE_INCOMPLETE)
    weight = on_time_weight = 0
    using_forecast = False
    late_critical = []
    for item, row in zip(value.deliverables, inputs["deliverables"], strict=True):
        due = _current_date(item.due, cutoff)
        accepted, basis = _acceptance(item.actual_acceptance, item.forecast_acceptance, cutoff)
        if not item.linked or not due or not accepted:
            return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_EVIDENCE_INCOMPLETE)
        using_forecast |= basis == "forecast"
        item_weight = settings.critical_weight if item.critical else settings.normal_weight
        delay = max(0, (accepted.date - due.date).days)
        row.update({"comparison_basis": basis, "delay_days": delay, "weight": item_weight})
        weight += item_weight
        on_time_weight += item_weight if not delay else 0
        if item.critical and delay:
            late_critical.append(item.id)
    if using_forecast and (outdated := _stale(value.forecast_update_due_at, cutoff)):
        return _dimension(DeliverablesAudit, inputs, outdated)
    score = Fraction(100 * on_time_weight, weight)
    inputs.update(
        {
            "total_weight": weight,
            "on_time_weight": on_time_weight,
            "late_critical_ids": late_critical,
            "uncapped_score": float(score),
        }
    )
    cap = None
    if late_critical and score > settings.late_critical_deliverable_cap:
        cap = AppliedCap(
            code=AppliedCapCode.LATE_CRITICAL_DELIVERABLE,
            limit=settings.late_critical_deliverable_cap,
            evidence_ids=tuple(late_critical),
        )
        score = Fraction(cap.limit)
    return _dimension(DeliverablesAudit, inputs, B10Reason.DELIVERABLES_SCORED, score, cap)


def _contract(
    value: ContractReview | None, cutoff: datetime, settings: PilotThresholds
) -> B10Dimension[ContractAudit]:
    inputs: dict[str, Any] = {
        "control_catalog_version": CONTROL_CATALOG_VERSION,
        "critical_weight": settings.critical_weight,
        "normal_weight": settings.normal_weight,
        "critical_failure_cap": settings.critical_contract_failure_cap,
    }
    if value is None:
        return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_MISSING)
    inputs.update(_audit_data(value, cutoff))
    if value.approved_contract is None or not _available(value.approved_contract, cutoff):
        return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_MISSING)
    total = compliant = 0
    critical_failures = []
    unknown = set(EPC_CONTROL_DIMENSIONS)
    ids = [check.id for check in value.controls]
    if not unique_ids(ids) or set(ids) - unknown:
        return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_CONTROLS_INCOMPLETE)
    for check, row in zip(value.controls, inputs["controls"], strict=True):
        if (
            check.outcome is ControlOutcome.UNKNOWN
            or not check.evidence
            or not all(_available(item, cutoff) for item in check.evidence)
            or not any(
                item.revision_id == value.approved_contract.revision_id for item in check.evidence
            )
        ):
            row["outcome"] = ControlOutcome.UNKNOWN
            continue
        if check.outcome is ControlOutcome.NOT_APPLICABLE:
            unknown.discard(check.id)
            continue
        if check.critical is None:
            continue
        unknown.discard(check.id)
        weight = settings.critical_weight if check.critical else settings.normal_weight
        total += weight
        if check.outcome is ControlOutcome.PASS:
            compliant += weight
        elif check.critical:
            critical_failures.append(check.id)
    if unknown:
        inputs["unknown_controls"] = sorted(unknown)
        return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_CONTROLS_INCOMPLETE)
    if not total:
        return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_CONTROLS_NONE_APPLY)
    score = Fraction(100 * compliant, total)
    inputs.update(
        {
            "total_weight": total,
            "compliant_weight": compliant,
            "critical_failure_ids": critical_failures,
            "uncapped_score": float(score),
        }
    )
    cap = None
    if critical_failures and score > settings.critical_contract_failure_cap:
        cap = AppliedCap(
            code=AppliedCapCode.CRITICAL_CONTRACT_FAILURE,
            limit=settings.critical_contract_failure_cap,
            evidence_ids=tuple(critical_failures),
        )
        score = Fraction(cap.limit)
    return _dimension(ContractAudit, inputs, B10Reason.CONTRACT_SCORED, score, cap)


def score_b10(
    inputs: B10Inputs, *, cutoff: datetime, settings: PilotThresholds = PILOT_THRESHOLDS
) -> B10Report:
    """Compute the four pilot dimensions for one immutable cut-off."""
    if cutoff.utcoffset() is None:
        raise ValueError("B10 scoring requires a timezone-aware cut-off")
    return B10Report(
        cutoff=cutoff,
        schedule=_schedule(inputs.schedule, cutoff, settings),
        cost=_cost(inputs.cost, cutoff, settings),
        deliverables=_deliverables(inputs.deliverables, cutoff, settings),
        contract_v1=_contract(inputs.contract_v1, cutoff, settings),
    )


def snapshot_cutoff(captured_at: datetime) -> datetime:
    """Legacy snapshot timestamps are stored as UTC without an offset."""
    return (
        captured_at.replace(tzinfo=UTC)
        if captured_at.utcoffset() is None
        else captured_at.astimezone(UTC)
    )


def unassessed_historical_b10(captured_at: datetime) -> B10Report:
    """Expose a legacy snapshot's lack of an assessment; never read today's sources."""
    report = score_b10(B10Inputs(), cutoff=snapshot_cutoff(captured_at))
    reason = B10Reason.SNAPSHOT_NOT_ASSESSED
    explanation = {"reason_code": reason, "reason_text": _REASONS[reason]}
    return report.model_copy(
        update={
            "schedule": report.schedule.model_copy(update=explanation),
            "cost": report.cost.model_copy(update=explanation),
            "deliverables": report.deliverables.model_copy(update=explanation),
            "contract_v1": report.contract_v1.model_copy(update=explanation),
        }
    )


def expire_snapshot_forecasts(report: B10Report, *, now: datetime) -> B10Report:
    """Do not present an expired forecast as current; never mutate the snapshot."""
    now = snapshot_cutoff(now)
    changes = {}
    for key, card, relies_on_forecast in (
        (
            "schedule",
            report.schedule,
            any(row.comparison_basis == "forecast" for row in report.schedule.inputs.milestones),
        ),
        ("cost", report.cost, True),
        (
            "deliverables",
            report.deliverables,
            any(
                row.comparison_basis == "forecast"
                for row in report.deliverables.inputs.deliverables
            ),
        ),
    ):
        due = card.inputs.forecast_update_due_at
        if card.score is not None and relies_on_forecast and due is not None and now > due:
            reason = B10Reason.FORECAST_EXPIRED
            changes[key] = card.model_copy(
                update={
                    "score": None,
                    "band": B10Band.NO_DATA,
                    "reason_code": reason,
                    "reason_text": _REASONS[reason],
                    "confidence": "insufficient",
                    "caps_applied": (),
                }
            )
    return report.model_copy(update=changes) if changes else report


class B10ScoringService:
    """Read each dimension once at the same cut-off in the caller's transaction."""

    def __init__(
        self,
        *,
        schedule: ScheduleSource | None = None,
        cost: CostSource | None = None,
        deliverables: DeliverablesSource | None = None,
        contract: ContractSource | None = None,
    ) -> None:
        self._schedule = schedule
        self._cost = cost
        self._deliverables = deliverables
        self._contract = contract

    async def evaluate(self, project_id: UUID, tenant_id: UUID, cutoff: datetime) -> B10Report:
        # Read sequentially: real adapters may share the same AsyncSession.
        return score_b10(
            B10Inputs(
                schedule=await self._schedule.read_schedule(project_id, tenant_id, cutoff)
                if self._schedule is not None
                else None,
                cost=await self._cost.read_cost(project_id, tenant_id, cutoff)
                if self._cost is not None
                else None,
                deliverables=await self._deliverables.read_deliverables(
                    project_id, tenant_id, cutoff
                )
                if self._deliverables is not None
                else None,
                contract_v1=await self._contract.read_contract(project_id, tenant_id, cutoff)
                if self._contract is not None
                else None,
            ),
            cutoff=cutoff,
        )
