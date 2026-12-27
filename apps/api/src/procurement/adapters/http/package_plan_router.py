"""Operational purchasing plan; never reads the RFQ sample repository."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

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
from src.procurement.domain.package_status_risk import PackageStatus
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


class PurchaseDeadlineView(_Strict):
    package_id: UUID
    buy_by: date | None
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


class ProcurementPlanView(_Strict):
    project_id: UUID
    as_of: date
    packages: list[ProcurementPackageView]
    deadlines: list[PurchaseDeadlineView]
    coverage: list[PurchaseCoverageView]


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
    as_of = datetime.now(UTC).date()
    return _project_plan(await repo.read_plan_snapshot(as_of=as_of), project_id=project_id, as_of=as_of)


def _project_plan(snapshot: dict[str, Any], *, project_id: UUID, as_of: date) -> ProcurementPlanView:
    packages = [_package(item) for item in snapshot["packages"]]
    by_id = {package.id: package for package in packages}
    rows = project_purchase_plan((PlanPackage(
        id=package.id, reference=package.reference,
        status=package.current_status.status if package.current_status else None,
        has_issue_evidence=any(event.status is PackageStatus.ORDER_ISSUED for event in package.status_history),
        # This cut has no repository of confirmed dates. Never use the activity preview here.
    ) for package in packages), as_of=as_of, policy=PurchasePolicy())
    branches = group_purchase_plan_by_wbs(plan=rows, nodes=(ApprovedPlanNode(
        node_id=UUID(item["node_id"]), parent_id=UUID(item["parent_id"]) if item["parent_id"] else None,
        code=item["code"], name=item["name"], sort_order=item["sort_order"],
    ) for item in snapshot["nodes"]), links={package.id: package.wbs.node_id for package in packages})
    return ProcurementPlanView(
        project_id=project_id, as_of=as_of, packages=[by_id[row.package.id] for row in rows],
        deadlines=[PurchaseDeadlineView(
            package_id=row.package.id, buy_by=row.package.confirmed_limit, days_remaining=row.days_remaining,
            band=row.band, purchased=row.package.purchased,
            missing_reason="timing_not_confirmed" if row.package.confirmed_limit is None else None,
        ) for row in rows],
        coverage=[PurchaseCoverageView(
            node_id=branch.node.node_id, code=branch.node.code, name=branch.node.name, depth=branch.depth,
            state=branch.coverage.state, package_ids=list(branch.package_ids),
            outstanding_package_ids=[row.package.id for row in branch.coverage.outstanding],
            first_open_package_id=branch.coverage.first_open_limit.package.id if branch.coverage.first_open_limit else None,
        ) for branch in branches],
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


@router.post("/packages/{package_id}/status-events", status_code=status.HTTP_201_CREATED,
             response_model=ProcurementPackageStatusEvent, dependencies=[Depends(require_package_plan_editor)],
             responses={404: {"description": "Package not found"}})
async def record_procurement_package_status(
    package_id: UUID, body: RecordProcurementPackageStatus, actor: User = Depends(get_current_user),
    repo: PackagePlanRepository = Depends(get_package_plan_repository),
) -> ProcurementPackageStatusEvent:
    if body.effective_on > datetime.now(UTC).date():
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
