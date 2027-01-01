"""Operational purchasing plan; never reads the RFQ sample repository."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.alerts.domain.enums import AlertSeverity
from src.analysis.application.canonical_structured_wbs_links import (
    ImmutableXLSXRowReader,
    ReadStructuredWBSLinksService,
    StructuredRowReader,
)
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session_with_tenant
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.documents.adapters.storage.factory import build_storage_service
from src.procurement.adapters.persistence.approved_need_date import (
    NeedDateMissing,
    resolve_linked_approved_need_date,
)
from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from src.procurement.domain.package_cost_summary import (
    COST_BASELINE,
    CostLineError,
    PackageCosts,
    from_budget_rows,
    rollup_by_node,
)
from src.procurement.domain.package_deadlines import (
    BuyBy,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_milestone_alerts import MilestoneBand
from src.procurement.domain.package_status_risk import PackageStatus
from src.procurement.domain.plan_buy_by import SupplyPath, supply_buy_by
from src.procurement.domain.plan_milestone_alerts import (
    PlanMilestoneSource,
    plan_milestone_alerts,
)
from src.procurement.domain.plan_projection import (
    Coverage,
    PlanPackage,
    PurchaseBand,
    PurchasePolicy,
    project_purchase_plan,
)
from src.procurement.domain.plan_wbs_view import ApprovedPlanNode, group_purchase_plan_by_wbs

router = APIRouter(prefix="/projects/{project_id}/procurement-plan", tags=["procurement-plan"])

Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
PlanText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PackageSourcingStrategy(StrEnum):
    OWN_SUPPLY = "own_supply"
    SUBCONTRACT_WITH_SUPPLY = "subcontract_with_supply"
    SUBCONTRACT_INSTALLATION_ONLY = "subcontract_installation_only"


class ProcurementIncoterm(_Strict):
    code: Literal["EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF"]
    place: PlanText


class ProcurementComponentInput(_Strict):
    reference: Reference
    name: PlanText
    strategy: PackageSourcingStrategy


class ProcurementComponentView(ProcurementComponentInput):
    id: UUID


class CreateProcurementPackage(_Strict):
    reference: Reference
    name: PlanText
    wbs_node_id: UUID
    incoterm: ProcurementIncoterm | None = None
    components: list[ProcurementComponentInput] = Field(default_factory=list, max_length=200)


class ReassignProcurementPackage(_Strict):
    expected_node_id: UUID
    expected_baseline_id: UUID
    new_node_id: UUID

    @model_validator(mode="after")
    def different_node(self) -> ReassignProcurementPackage:
        if self.expected_node_id == self.new_node_id:
            raise ValueError("Select a different WBS node")
        return self


class ProcurementWBSLinkView(_Strict):
    node_id: UUID
    code: str
    name: str
    baseline_id: UUID
    baseline_no: int


class ProcurementWBSLinkHistory(_Strict):
    link_revision: int
    baseline_id: UUID
    node_id: UUID
    linked_at: datetime


class RecordProcurementPackageStatus(_Strict):
    status: PackageStatus
    effective_on: date


class ProcurementPackageStatusEvent(RecordProcurementPackageStatus):
    id: UUID
    recorded_at: AwareDatetime
    actor_id: UUID

    @field_validator("recorded_at")
    @classmethod
    def use_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class ProcurementPackageView(_Strict):
    id: UUID
    reference: str
    name: str
    wbs: ProcurementWBSLinkView
    incoterm: ProcurementIncoterm | None
    components: list[ProcurementComponentView]
    wbs_history: list[ProcurementWBSLinkHistory]
    current_status: ProcurementPackageStatusEvent | None
    status_history: list[ProcurementPackageStatusEvent]
    # Criticidad introducida a mano; no se deriva del camino crítico. Falso por defecto.
    critical: bool


class PurchaseDeadlineView(_Strict):
    package_id: UUID
    buy_by: date | None
    # «Comprar antes de» puede venir de una estimación de C2Pro: se enseña, pero marcado.
    is_estimate: bool
    days_remaining: int | None
    band: PurchaseBand | None
    purchased: bool
    missing_reason: Literal["timing_not_confirmed"] | None


class PurchaseCoverageView(_Strict):
    node_id: UUID
    code: str
    name: str
    depth: int
    state: Coverage | None
    package_ids: list[UUID]
    outstanding_package_ids: list[UUID]
    first_open_package_id: UUID | None


class PlanMilestoneAlertView(_Strict):
    package_id: UUID
    package_reference: str
    package_name: str
    kind: str
    title: str
    due_date: date | None
    severity: AlertSeverity
    band: MilestoneBand
    missing_reason: str | None
    # El límite que dispara la alerta es una estimación de C2Pro, no una confirmación.
    is_estimate: bool = False


class ProcurementPlanView(_Strict):
    project_id: UUID
    as_of: date
    packages: list[ProcurementPackageView]
    deadlines: list[PurchaseDeadlineView]
    coverage: list[PurchaseCoverageView]
    # Los tres importes y sus dos comparaciones, por paquete y por nodo de la WBS aprobada.
    package_costs: list[PackageCostsByPackage] = []
    node_costs: list[PackageCostsByNode] = []
    # Alertas C4 por hito, calculadas al leer el plan. No tocan Salud ni los plazos contractuales.
    milestone_alerts: list[PlanMilestoneAlertView] = []


class NeedActivityOption(_Strict):
    link_event_id: UUID
    activity_name: str | None
    activity: str | None
    row_locator: str


class NeedActivityOptions(_Strict):
    activities: list[NeedActivityOption]
    list_may_be_incomplete: bool


class NeedDatePreview(_Strict):
    needed_on_site: date | None = None
    activity: str | None = None
    row_locator: str | None = None
    missing_reason: NeedDateMissing | None = None


def get_need_date_reader() -> StructuredRowReader:
    return ImmutableXLSXRowReader(build_storage_service(), ExcelFileParser())


async def get_package_plan_repository(
    project_id: UUID, actor: User = Depends(get_current_user),
) -> AsyncIterator[PackagePlanRepository]:
    async with get_session_with_tenant(actor.tenant_id) as db:
        repo = PackagePlanRepository(db, actor.tenant_id, project_id)
        if not await repo.project_exists():
            raise HTTPException(404, "Project not found")
        yield repo


def require_package_plan_editor(actor: User = Depends(get_current_user)) -> None:
    if actor.role not in (UserRole.ADMIN, UserRole.USER) or not actor.is_active:
        raise HTTPException(403, "Editing the procurement plan requires a project editor")


def _package(row: Mapping[str, Any]) -> ProcurementPackageView:
    history = row["status_history"]
    return ProcurementPackageView(
        id=row["id"], reference=row["reference"], name=row["name"],
        wbs=ProcurementWBSLinkView(
            node_id=row["wbs_node_id"], code=row["wbs_code"], name=row["wbs_name"],
            baseline_id=row["baseline_id"], baseline_no=row["baseline_no"],
        ),
        incoterm=ProcurementIncoterm(code=row["incoterm_code"], place=row["incoterm_place"]) if row["incoterm_code"] else None,
        components=row["components"], wbs_history=row["wbs_history"],
        current_status=history[0] if history else None, status_history=history,
        critical=row["critical"],
    )


def _integrity_error(exc: IntegrityError) -> HTTPException | None:
    cause = exc.orig.__cause__ if exc.orig is not None else None
    if getattr(cause, "message", None) == "PROCUREMENT_APPROVED_WBS_NODE_REQUIRED":
        return HTTPException(422, "The package needs a node of the current approved WBS")
    # The package reference is auto-named by PostgreSQL; the component index has an explicit name.
    if getattr(cause, "constraint_name", None) in {
        "procurement_packages_tenant_id_project_id_reference_key", "uq_procurement_component_reference",
    }:
        return HTTPException(409, "Package or component reference already exists in this plan")
    return None


@router.get("", response_model=ProcurementPlanView)
async def read_procurement_plan(
    project_id: UUID, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPlanView:
    # Paquetes, WBS e importes salen del mismo snapshot: una sola consulta, no dos lecturas.
    # El día del proyecto es el de Madrid, que es lo que fecha el plan y la restricción de la base.
    as_of = _project_today()
    snapshot = await repo.read_plan_snapshot(as_of=as_of)
    return _project_plan(snapshot, project_id=project_id, as_of=as_of, costs=snapshot["costs"])


def _cost_fields(summary: Any) -> dict[str, Any]:
    return {
        "contracted": summary.contracted, "forecast": summary.forecast, "purchased": summary.purchased,
        "variance_vs_forecast": summary.variance_vs_forecast,
        "margin_vs_contracted": summary.margin_vs_contracted,
        "unbudgeted_cost": summary.unbudgeted_cost,
    }

_STAGE_FIELDS = {
    "fabrication": "fabrication",
    "inspection_or_fat": "inspection_or_fat",
    "transport": "transport",
    "customs": "customs",
}


def _jsonb_value(value: Any, parse: Callable[[str], Any]) -> Any:
    """El snapshot del plan llega del jsonb: fechas y marcas de tiempo vuelven como texto."""

    return parse(value) if isinstance(value, str) else value


def _duration(step: Mapping[str, Any]) -> ProcurementDuration:
    return ProcurementDuration(
        int(step["calendar_days"]),
        TimingEvidence(ProcurementTimingOrigin(step["evidence_origin"]), step["evidence_ref"]),
    )


def _confirmed_limit(row: Mapping[str, Any]) -> BuyBy:
    """«Comprar antes de» del paquete: una sola regla, la del dominio.

    La fecha en obra menos la cadena más larga del recorrido guardado, con el ciclo de
    compra de D4 delante. Sin confirmación persistida no hay límite; sin orden de etapas
    tampoco, porque sumarlas en serie alargaría el plazo de más.
    """

    if row["timing_confirmed_at"] is None or row["timing_confirmed_by"] is None:
        return BuyBy()
    origin = row["route_order_evidence_origin"]
    order_evidence = (
        TimingEvidence(ProcurementTimingOrigin(origin), row["route_order_evidence_ref"])
        if origin and row["route_order_evidence_ref"]
        else None
    )
    steps = {step["stage"]: step for step in (row.get("route_steps") or [])}
    stages = {
        field: (_duration(steps[name]) if name in steps else None)
        for name, field in _STAGE_FIELDS.items()
    }
    predecessors: dict[str, tuple[str, ...] | None] = {
        name: (tuple(step["predecessors"]) if step.get("predecessors") is not None else None)
        for name, step in steps.items()
    }
    cycle_days = row.get("purchase_cycle_days")
    cycle = (
        ProcurementDuration(
            int(cycle_days),
            TimingEvidence(ProcurementTimingOrigin.PROJECT_DEFAULT, "purchase-cycle-days"),
        )
        if cycle_days is not None
        else None
    )
    required = _jsonb_value(row["required_on_site"], date.fromisoformat)
    confirmed_at = _jsonb_value(row["timing_confirmed_at"], datetime.fromisoformat)
    return supply_buy_by(
        SupplyPath(
            needed_on_site=(
                OnSiteDate(
                    required,
                    TimingEvidence(
                        ProcurementTimingOrigin.USER_CONFIRMED,
                        f"purchase-plan:{row['id']}:{confirmed_at.isoformat()}",
                    ),
                )
                if required is not None
                else None
            ),
            purchase_cycle=cycle,
            predecessors=predecessors,
            order_evidence=order_evidence,
            **stages,
        )
    )


def _project_plan(
    snapshot: dict[str, Any], *, project_id: UUID, as_of: date,
    costs: Mapping[UUID, dict[str, Any]] | None = None,
) -> ProcurementPlanView:
    packages = [_package(item) for item in snapshot["packages"]]
    by_id = {package.id: package for package in packages}
    # El snapshot llega del jsonb con los identificadores en texto; la vista los tiene como UUID.
    by_package_id = {str(item["id"]): item for item in snapshot["packages"]}
    limits = {key: _confirmed_limit(row) for key, row in by_package_id.items()}
    rows = project_purchase_plan((PlanPackage(
        id=package.id, reference=package.reference,
        status=package.current_status.status if package.current_status else None,
        has_issue_evidence=any(event.status is PackageStatus.ORDER_ISSUED for event in package.status_history),
        # Solo el límite confirmado y persistido; la vista previa de actividad nunca cuenta.
        buy_by=limits[str(package.id)].limit,
        lead_days=limits[str(package.id)].lead_days,
        # Criticidad persistida del paquete (#1555): sin ella el proyector no puede distinguir
        # el umbral estándar del crítico y no pinta banda «Justo».
        critical=by_package_id[str(package.id)]["critical"],
    ) for package in packages), as_of=as_of, policy=PurchasePolicy())
    branches = group_purchase_plan_by_wbs(plan=rows, nodes=(ApprovedPlanNode(
        node_id=UUID(item["node_id"]), parent_id=UUID(item["parent_id"]) if item["parent_id"] else None,
        code=item["code"], name=item["name"], sort_order=item["sort_order"],
    ) for item in snapshot["nodes"]), links={package.id: package.wbs.node_id for package in packages})
    costs = costs or {}
    # Sin moneda en el paquete no hay unidad acreditada: no se supone EUR.
    package_currency = {
        package.id: (costs.get(package.id, {}).get("currency") or None) for package in packages
    }
    summaries = {
        package.id: from_budget_rows(
            purchased=costs.get(package.id, {"amount": None})["amount"],
            rows=costs.get(package.id, {"rows": []})["rows"],
            currency=package_currency[package.id],
        )
        for package in packages
    }
    package_costs = [
        PackageCostsByPackage(
            package_id=package_id,
            currency=costs.get(package_id, {}).get("currency") or "",
            **_cost_fields(summary),
        )
        for package_id, summary in summaries.items()
    ]
    # El roll-up por nodo se agrupa por el código del nodo en texto y vuelve a UUID al montar la vista.
    # Cada paquete entra con su moneda: un nodo que mezcla monedas no suma, se queda «sin dato».
    by_node: dict[str, list[tuple[str | None, PackageCosts]]] = {}
    for package in packages:
        key = str(package.wbs.node_id)
        by_node.setdefault(key, []).append((package_currency[package.id], summaries[package.id]))
    # La moneda del nodo es la que comparten sus paquetes; si mezclan o falta en alguno,
    # el nodo no muestra moneda ni importes (no se hereda la del primero que llegue).
    node_costs = [
        PackageCostsByNode(
            node_id=UUID(node_id),
            currency=_shared_currency(by_node[node_id]) or "",
            **_cost_fields(summary),
        )
        for node_id, summary in rollup_by_node(by_node).items()
    ]
    # C4: cada paquete aporta el hito que el plan acredita. Regla de Dirección: lo comprado no
    # alerta nunca y sin estado registrado se evalúa como no comprado. La criticidad del paquete
    # ensancha la ventana de «Justo» y viaja con su hito.
    alerts = plan_milestone_alerts(
        (PlanMilestoneSource(
            package_id=row.package.id, reference=row.package.reference,
            name=by_id[row.package.id].name,
            # Firme o estimado: si hay límite se evalúa por fecha; «sin evidencia» solo si no lo hay.
            limit=row.package.shown_limit,
            lead_days=row.package.lead_days,
            purchased=row.package.purchased,
            critical=row.package.critical is True,
            limit_is_estimate=row.package.limit_is_estimate,
        ) for row in rows),
        as_of=as_of, policy=PurchasePolicy(),
    )
    return ProcurementPlanView(
        project_id=project_id, as_of=as_of, packages=[by_id[row.package.id] for row in rows],
        deadlines=[PurchaseDeadlineView(
            package_id=row.package.id, buy_by=row.package.shown_limit,
            is_estimate=row.package.limit_is_estimate, days_remaining=row.days_remaining,
            band=row.band, purchased=row.package.purchased,
            missing_reason="timing_not_confirmed" if row.package.shown_limit is None else None,
        ) for row in rows],
        coverage=[PurchaseCoverageView(
            node_id=branch.node.node_id, code=branch.node.code, name=branch.node.name, depth=branch.depth,
            state=branch.coverage.state, package_ids=list(branch.package_ids),
            outstanding_package_ids=[row.package.id for row in branch.coverage.outstanding],
            first_open_package_id=branch.coverage.first_open_limit.package.id if branch.coverage.first_open_limit else None,
        ) for branch in branches],
        package_costs=package_costs, node_costs=node_costs,
        milestone_alerts=[PlanMilestoneAlertView(
            package_id=alert.package_id, package_reference=alert.package_reference,
            package_name=alert.package_name, kind=alert.kind, title=alert.title,
            due_date=alert.due_date, severity=alert.severity, band=alert.band,
            missing_reason=alert.missing_reason, is_estimate=alert.is_estimate,
        ) for alert in alerts],
    )


async def _locked_package(repo: PackagePlanRepository, package_id: UUID) -> dict[str, Any]:
    # Use the same project lock order as the S7 reader before seeing package/WBS context.
    await repo.db.scalar(text(
        "SELECT id FROM projects WHERE tenant_id=:tenant AND id=:project FOR KEY SHARE"
    ), repo.scope)
    packages = await repo.read(package_id)
    if not packages:
        raise HTTPException(404, "Package not found")
    return packages[0]


@router.get("/packages/{package_id}/need-activities", response_model=NeedActivityOptions)
async def list_need_activities(
    package_id: UUID,
    response: Response,
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
    reader: StructuredRowReader = Depends(get_need_date_reader),
) -> NeedActivityOptions:
    response.headers["Cache-Control"] = "private, no-store"
    package = await _locked_package(repo, package_id)
    limit = 20
    links = await ReadStructuredWBSLinksService(repo.db, reader).list(
        tenant_id=repo.scope["tenant"], project_id=repo.scope["project"],
        filter_family="schedule", filter_node_id=package["wbs_node_id"],
        filter_baseline_id=package["baseline_id"], limit=limit,
    )
    return NeedActivityOptions(
        activities=[
            NeedActivityOption(link_event_id=link.event_id, activity_name=link.verified_activity_name,
                               activity=link.verified_activity_id, row_locator=link.source_locator)
            for link in links if link.state == "CURRENT" and link.verified_start_date is not None
        ],
        list_may_be_incomplete=len(links) == limit,
    )


@router.get("/packages/{package_id}/need-date-preview", response_model=NeedDatePreview)
async def preview_need_date(
    package_id: UUID,
    link_event_id: UUID,
    response: Response,
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
    reader: StructuredRowReader = Depends(get_need_date_reader),
) -> NeedDatePreview:
    response.headers["Cache-Control"] = "private, no-store"
    package = await _locked_package(repo, package_id)
    result = await resolve_linked_approved_need_date(
        repo.db, reader=reader, tenant_id=repo.scope["tenant"], project_id=repo.scope["project"],
        wbs_node_id=package["wbs_node_id"], link_event_id=link_event_id, cutoff=datetime.now(UTC),
    )
    if isinstance(result, NeedDateMissing):
        return NeedDatePreview(missing_reason=result)
    if result.link_evidence.wbs_baseline_id != package["baseline_id"]:
        return NeedDatePreview(missing_reason=NeedDateMissing.UNVERIFIED_LINK)
    return NeedDatePreview(needed_on_site=result.value, activity=result.milestone_key, row_locator=result.row_locator)


@router.post("/packages", status_code=status.HTTP_201_CREATED, response_model=ProcurementPackageView,
             dependencies=[Depends(require_package_plan_editor)],
             responses={409: {"description": "A package or component reference already exists"}})
async def create_procurement_package(
    body: CreateProcurementPackage, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPackageView:
    package_id = uuid4()
    try:
        await repo.create(package_id, {
            "reference": body.reference, "name": body.name, "wbs_node_id": body.wbs_node_id,
            "incoterm_code": body.incoterm.code if body.incoterm else None,
            "incoterm_place": body.incoterm.place if body.incoterm else None,
        }, [{"id": uuid4(), **component.model_dump(mode="json")} for component in body.components])
        (row,) = await repo.read(package_id)
        result = _package(row)
        await repo.db.commit()
    except IntegrityError as exc:
        await repo.db.rollback()
        if mapped := _integrity_error(exc):
            raise mapped from exc
        raise
    return result


@router.put("/packages/{package_id}/wbs-link", response_model=ProcurementPackageView,
            dependencies=[Depends(require_package_plan_editor)],
            responses={404: {"description": "Package not found"}, 409: {"description": "Package link or baseline changed"}})
async def reassign_procurement_package(
    package_id: UUID, body: ReassignProcurementPackage, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPackageView:
    try:
        if not await repo.reassign(package_id, **body.model_dump()):
            if not await repo.read(package_id):
                raise HTTPException(404, "Package not found")
            raise HTTPException(409, "The package link or approved WBS changed; reload the plan before reassigning")
        (row,) = await repo.read(package_id)
        result = _package(row)
        await repo.db.commit()
    except IntegrityError as exc:
        await repo.db.rollback()
        if mapped := _integrity_error(exc):
            raise mapped from exc
        raise
    return result


class SetPackageCritical(_Strict):
    critical: bool


@router.put("/packages/{package_id}/critical", response_model=ProcurementPackageView,
            dependencies=[Depends(require_package_plan_editor)],
            responses={404: {"description": "Package not found"}})
async def set_package_critical(
    package_id: UUID, body: SetPackageCritical, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPackageView:
    """Marca o desmarca el paquete como crítico; es un dato de entrada, no un cálculo."""

    if not await repo.set_critical(package_id, critical=body.critical):
        raise HTTPException(404, "Package not found")
    (row,) = await repo.read(package_id)
    result = _package(row)
    await repo.db.commit()
    return result


@router.post("/packages/{package_id}/status-events", status_code=status.HTTP_201_CREATED,
             response_model=ProcurementPackageStatusEvent, dependencies=[Depends(require_package_plan_editor)],
             responses={404: {"description": "Package not found"}})
async def record_procurement_package_status(
    package_id: UUID, body: RecordProcurementPackageStatus, actor: User = Depends(get_current_user),
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPackageStatusEvent:
    if body.effective_on > _project_today():
        raise HTTPException(422, "A package milestone cannot be dated in the future")
    try:
        row = await repo.record_status(package_id, event_id=uuid4(), actor_id=actor.id,
                                       status=body.status, effective_on=body.effective_on)
        if row is None:
            raise HTTPException(404, "Package not found")
        event = ProcurementPackageStatusEvent.model_validate(row)
        await repo.db.commit()
    except IntegrityError as exc:
        await repo.db.rollback()
        cause = exc.orig.__cause__ if exc.orig is not None else None
        if getattr(cause, "constraint_name", None) == "ck_procurement_status_effective_date":
            raise HTTPException(422, "A package milestone cannot be dated in the future") from exc
        raise
    return event


Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
ItemCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class PackageCostsView(_Strict):
    """Contracted, approved cost baseline, purchased and the two comparisons; None is «sin dato»."""

    currency: str
    contracted: Decimal | None = None
    forecast: Decimal | None = None
    purchased: Decimal | None = None
    variance_vs_forecast: Decimal | None = None
    margin_vs_contracted: Decimal | None = None
    unbudgeted_cost: Decimal | None = None


class PackageCostLineView(_Strict):
    item_code: str
    parent_item_code: str | None = None
    amount: Decimal
    # La moneda de la propia linea, la de budget_forecast_lines. None es «sin dato»:
    # nunca se rellena con la del paquete, que puede ser otra.
    currency: str | None = None


class PackageCostsDetail(PackageCostsView):
    lines: list[PackageCostLineView]


class SetPackageAmount(_Strict):
    amount: Money | None = None
    # Sin moneda no se escribe: la lectura no la supone, así que la escritura la exige.
    currency: Currency


class LinkPackageCostLine(_Strict):
    item_code: ItemCode
    parent_item_code: ItemCode | None = None


PROJECT_TIMEZONE = ZoneInfo("Europe/Madrid")


def _project_today(now: datetime | None = None) -> date:
    """El día del proyecto, no el de Greenwich: a primera hora UTC va un día por detrás."""
    return (now or datetime.now(UTC)).astimezone(PROJECT_TIMEZONE).date()


def _shared_currency(entries: Sequence[tuple[str | None, PackageCosts]]) -> str | None:
    """La única moneda del nodo, o None si mezcla o le falta a alguno."""
    currencies = {currency for currency, _ in entries}
    return currencies.pop() if len(currencies) == 1 and None not in currencies else None


def _costs_detail(entry: Mapping[str, Any] | None) -> PackageCostsDetail:
    data = entry or {"amount": None, "currency": None, "rows": []}
    # La moneda del paquete se acredita o no se pone: nada de suponer EUR.
    currency = data["currency"] or ""
    try:
        summary = from_budget_rows(purchased=data["amount"], rows=data["rows"], currency=currency)
    except CostLineError:
        # Una partida que el dominio no puede leer (una contratada negativa, que el importador
        # sí deja) deja los importes sin dato en vez de tumbar la ficha entera con un 500.
        summary = PackageCosts(purchased=None)
    return PackageCostsDetail(
        currency=currency,
        contracted=summary.contracted, forecast=summary.forecast, purchased=summary.purchased,
        variance_vs_forecast=summary.variance_vs_forecast,
        margin_vs_contracted=summary.margin_vs_contracted, unbudgeted_cost=summary.unbudgeted_cost,
        lines=[PackageCostLineView(item_code=code, parent_item_code=parent, amount=amount,
                                   currency=line_currency or None)
               for role, code, amount, parent, line_currency in data["rows"] if role == COST_BASELINE],
    )


class ContractedPart(_Strict):
    item_code: str
    description: str | None = None
    # Decimal como en las líneas de coste: el repositorio ya lo deja en céntimos, y una partida
    # negativa (un ajuste del presupuesto) se lee en vez de tumbar la lista entera.
    amount: Decimal
    currency: str


class ContractedParts(_Strict):
    parts: list[ContractedPart] = []


@router.get("/contracted-parts", response_model=ContractedParts,
            responses={404: {"description": "Project not found"}})
async def read_contracted_parts(
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ContractedParts:
    """Partidas contratadas del proyecto, para elegir de dónde cuelga una línea de coste."""

    return ContractedParts(parts=[ContractedPart(**part) for part in await repo.read_contracted_parts()])


@router.get("/packages/{package_id}/costs", response_model=PackageCostsDetail,
            responses={404: {"description": "Package not found"}})
async def read_package_costs(
    package_id: UUID, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> PackageCostsDetail:
    costs = await repo.read_cost_rows(package_id)
    if package_id not in costs:
        raise HTTPException(404, "Package not found")
    return _costs_detail(costs[package_id])


@router.put("/packages/{package_id}/amount", response_model=PackageCostsDetail,
            dependencies=[Depends(require_package_plan_editor)],
            responses={404: {"description": "Package not found"}})
async def set_package_amount(
    package_id: UUID, body: SetPackageAmount, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> PackageCostsDetail:
    if await repo.set_amount(package_id, amount=body.amount, currency=body.currency) is None:
        raise HTTPException(404, "Package not found")
    result = _costs_detail((await repo.read_cost_rows(package_id)).get(package_id))
    await repo.db.commit()
    return result


@router.post("/packages/{package_id}/costs", status_code=status.HTTP_201_CREATED,
             response_model=PackageCostsDetail, dependencies=[Depends(require_package_plan_editor)],
             responses={404: {"description": "Package not found"},
                        409: {"description": "That cost line is already linked"},
                        422: {"description": "The code has no approved cost line or the parent is not contracted"}})
async def link_package_cost_line(
    package_id: UUID, body: LinkPackageCostLine, actor: User = Depends(get_current_user),
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> PackageCostsDetail:
    if package_id not in await repo.read_cost_rows(package_id):
        raise HTTPException(404, "Package not found")
    outcome = await repo.link_cost_line(
        package_id, item_code=body.item_code, parent_item_code=body.parent_item_code, actor_id=actor.id,
    )
    if outcome == "unknown_line":
        raise HTTPException(422, "No approved cost line carries that code")
    if outcome == "parent_not_contracted":
        raise HTTPException(422, "The parent must be a contracted part of this package")
    if outcome == "already_linked":
        raise HTTPException(409, "That cost line is already linked to this package")
    result = _costs_detail((await repo.read_cost_rows(package_id)).get(package_id))
    await repo.db.commit()
    return result


@router.delete("/packages/{package_id}/costs/{item_code}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_package_plan_editor)],
               responses={404: {"description": "That cost line is not linked to this package"}})
async def unlink_package_cost_line(
    package_id: UUID, item_code: str,
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> Response:
    if not await repo.unlink_cost_line(package_id, item_code):
        raise HTTPException(404, "That cost line is not linked to this package")
    await repo.db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ContractedPartLink(_Strict):
    item_code: str


@router.get("/packages/{package_id}/contracted-parts", response_model=ContractedParts,
            responses={404: {"description": "Package not found"}})
async def read_package_contracted_parts(
    package_id: UUID, repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ContractedParts:
    """Partidas contratadas que cuelgan de este paquete, para elegirlas en el editor."""

    if package_id not in await repo.read_cost_rows(package_id):
        raise HTTPException(404, "Package not found")
    return ContractedParts(parts=[
        ContractedPart(**part) for part in await repo.read_package_contracted_parts(package_id)
    ])


@router.post("/packages/{package_id}/contracted-parts", status_code=status.HTTP_201_CREATED,
             response_model=ContractedParts, dependencies=[Depends(require_package_plan_editor)],
             responses={404: {"description": "Package not found"},
                        409: {"description": "That part is already linked to this package"},
                        422: {"description": "The project has no contracted part with that code"}})
async def link_package_contracted_part(
    package_id: UUID, body: ContractedPartLink, actor: User = Depends(get_current_user),
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ContractedParts:
    if package_id not in await repo.read_cost_rows(package_id):
        raise HTTPException(404, "Package not found")
    outcome = await repo.link_contracted_part(package_id, item_code=body.item_code, actor_id=actor.id)
    if outcome == "unknown_part":
        raise HTTPException(422, "The project has no contracted part with that code")
    if outcome == "already_linked":
        raise HTTPException(409, "That part is already linked to this package")
    parts = ContractedParts(parts=[
        ContractedPart(**part) for part in await repo.read_package_contracted_parts(package_id)
    ])
    await repo.db.commit()
    return parts


@router.delete("/packages/{package_id}/contracted-parts/{item_code}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_package_plan_editor)],
               responses={404: {"description": "That part is not linked to this package"},
                          409: {"description": "That part still has cost lines linked"}})
async def unlink_package_contracted_part(
    package_id: UUID, item_code: str,
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> Response:
    outcome = await repo.unlink_contracted_part(package_id, item_code)
    if outcome == "has_cost_lines":
        raise HTTPException(409, "That part still has cost lines linked to this package")
    if outcome == "not_linked":
        raise HTTPException(404, "That part is not linked to this package")
    await repo.db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PackageCostsByPackage(PackageCostsView):
    package_id: UUID


class PackageCostsByNode(PackageCostsView):
    node_id: UUID
