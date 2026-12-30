"""
C2Pro - Projects HTTP Router

Minimal implementation for TS-E2E-SEC-TNT-001 E2E tests.
Refers to Suite ID: TS-E2E-PER-LRG-001.
"""

import asyncio
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeAlias, TypedDict
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

if TYPE_CHECKING:
    RequestType: TypeAlias = Request[Any]
else:
    RequestType = Request

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import String, case, cast, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from src.analysis.adapters.persistence.models import Alert
from src.analysis.domain.enums import AlertSeverity, AlertStatus
from src.bulk_operations.store import register_job
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session_with_tenant
from src.core.json_types import JsonDict
from src.core.tenants.types import require_tenant_id
from src.documents.adapters.persistence.processing_failure_reader import read_latest_project_failure
from src.documents.application.dtos import ProcessingFailure
from src.projects.adapters.persistence.models import ProjectORM
from src.projects.application.project_wbs_view import build_project_wbs_view
from src.projects.domain.models import ProjectPhase, ProjectType

router = APIRouter(prefix="/projects", tags=["projects"])


PROJECT_METADATA_VERSION_KEY = "version"
PROJECT_METADATA_LOCATION_KEY = "location"
PROJECT_METADATA_CLIENT_NAME_KEY = "client_name"
PROJECT_METADATA_BUDGET_PLANNED_KEY = "budget_planned"


class ProjectPayload(TypedDict):
    """Internal project representation used to construct API responses."""

    id: UUID
    tenant_id: UUID
    name: str
    code: str | None
    description: str | None
    project_type: str
    status: str
    phase: ProjectPhase | None
    coherence_score: float | None
    location: str | None
    client_name: str | None
    budget_planned: float | None
    estimated_budget: float | None
    currency: str
    version: int


class ProjectResponse(BaseModel):
    """Project response schema (compat for legacy and e2e suites)."""

    id: UUID
    tenant_id: UUID
    name: str
    code: str | None = None
    description: str | None = None
    project_type: str = "construction"
    status: str = "draft"
    phase: ProjectPhase | None = None
    coherence_score: float | None = None
    location: str | None = None
    client_name: str | None = None
    budget_planned: float | None = None
    estimated_budget: float | None = None
    currency: str = "EUR"
    version: int = 1


class ProjectProcessingFailure(ProcessingFailure):
    document_id: UUID


class ProjectDetailResponse(ProjectResponse):
    processing_failure: ProjectProcessingFailure | None = Field(
        default=None, description="Most recent current document processing failure, if any.",
    )


class ProjectListResponse(BaseModel):
    """Project list response."""

    items: list[ProjectResponse]
    total: int
    page: int = 1
    page_size: int = 20
    total_pages: int = 1


class ProjectQuickViewAlertResponse(BaseModel):
    """Compact alert payload for the project quick-view sheet."""

    id: UUID
    title: str
    severity: str
    status: str
    created_at: datetime


class ProjectQuickViewSummaryResponse(BaseModel):
    """Project quick-view summary used by the frontend sheet."""

    project_id: UUID
    tenant_id: UUID
    name: str
    code: str | None = None
    description: str | None = None
    project_type: str
    status: str
    phase: ProjectPhase | None = None
    coherence_score: float | None = None
    client_name: str | None = None
    open_alert_count: int = 0
    critical_alert_count: int = 0
    top_alerts: list[ProjectQuickViewAlertResponse] = Field(default_factory=list)
    updated_at: datetime


# One vocabulary with the projecttype enum and the ORM column (IR-6).
VALID_PROJECT_TYPES = frozenset(member.value for member in ProjectType)


class ProjectCreateRequest(BaseModel):
    """Create project payload."""

    name: str
    code: str | None = None
    description: str | None = None
    project_type: str = "construction"
    phase: ProjectPhase | None = None
    location: str | None = None
    client_name: str | None = None
    budget_planned: float | None = None
    estimated_budget: float | None = None
    currency: str = "EUR"

    @field_validator("project_type")
    @classmethod
    def validate_project_type(cls, v: str) -> str:
        if v not in VALID_PROJECT_TYPES:
            raise ValueError(
                f"Invalid project_type '{v}'. Must be one of: {sorted(VALID_PROJECT_TYPES)}"
            )
        return v


class ProjectUpdateRequest(BaseModel):
    """Update payload for PUT/PATCH."""

    name: str | None = None
    code: str | None = None
    description: str | None = None
    project_type: str | None = None
    status: str | None = None
    phase: ProjectPhase | None = None
    location: str | None = None
    client_name: str | None = None
    budget_planned: float | None = None
    estimated_budget: float | None = None
    currency: str | None = None
    expected_version: int | None = None

    @field_validator("project_type")
    @classmethod
    def validate_project_type(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_PROJECT_TYPES:
            raise ValueError(
                f"Invalid project_type '{v}'. Must be one of: {sorted(VALID_PROJECT_TYPES)}"
            )
        return v


def _project_to_response(project_data: ProjectPayload) -> ProjectResponse:
    """Normalize internal project dict into API contract."""
    return ProjectResponse(
        id=project_data["id"],
        tenant_id=project_data["tenant_id"],
        name=project_data["name"],
        code=project_data.get("code"),
        description=project_data.get("description"),
        project_type=project_data.get("project_type", "construction"),
        status=project_data.get("status", "draft"),
        phase=project_data.get("phase"),
        coherence_score=project_data.get("coherence_score"),
        location=project_data.get("location"),
        client_name=project_data.get("client_name"),
        budget_planned=project_data.get("budget_planned"),
        estimated_budget=project_data.get("estimated_budget"),
        currency=project_data.get("currency", "EUR"),
        version=project_data.get("version", 1),
    )


def _extract_project_metadata(project: ProjectORM) -> JsonDict:
    metadata = project.metadata_json or {}
    return metadata if isinstance(metadata, dict) else {}


def _project_orm_to_dict(project: ProjectORM) -> ProjectPayload:
    metadata = _extract_project_metadata(project)
    version = metadata.get(PROJECT_METADATA_VERSION_KEY, 1)
    return {
        "id": project.id,
        "tenant_id": project.tenant_id,
        "name": project.name,
        "code": project.code,
        "description": project.description,
        "project_type": project.project_type,
        "status": project.status,
        "phase": ProjectPhase(project.project_phase) if project.project_phase is not None else None,
        "coherence_score": project.coherence_score,
        "location": metadata.get(PROJECT_METADATA_LOCATION_KEY),
        "client_name": metadata.get(PROJECT_METADATA_CLIENT_NAME_KEY),
        "budget_planned": metadata.get(PROJECT_METADATA_BUDGET_PLANNED_KEY),
        "estimated_budget": project.estimated_budget,
        "currency": project.currency or "EUR",
        "version": int(version),
    }


def _severity_rank_expression() -> ColumnElement[int]:
    # PRODUCTION DATA SHAPE: the `alerts.severity` column is `character varying`, NOT the native
    # `alertseverity` enum type that the ORM maps it as. Comparing the column against enum-typed
    # literals makes Postgres look for a `varchar = alertseverity` operator that does not exist
    # (asyncpg UndefinedFunctionError -> HTTP 500 at query-plan time, even for projects with zero
    # alerts). Compare the column AS TEXT against the enum *values* so the operator always resolves
    # as `varchar = varchar` — correct whether the column is varchar (prod) or the enum (ORM/tests).
    severity_text = cast(Alert.severity, String)
    return case(
        (severity_text == AlertSeverity.CRITICAL.value, 0),
        (severity_text == AlertSeverity.HIGH.value, 1),
        (severity_text == AlertSeverity.MEDIUM.value, 2),
        (severity_text == AlertSeverity.LOW.value, 3),
        else_=4,
    )


def _severity_rank_value(severity: AlertSeverity | str) -> int:
    normalized = severity.value if hasattr(severity, "value") else str(severity).lower()
    return {
        "critical": 0,
        "high": 1,
        "medium": 2,
        "low": 3,
    }.get(normalized, 4)


def _build_project_quick_view_summary(
    *,
    project: ProjectORM,
    alerts: Sequence[Alert],
    coherence_score: float | None,
) -> ProjectQuickViewSummaryResponse:
    project_data = _project_orm_to_dict(project)
    open_alerts = sorted(
        (alert for alert in alerts if alert.status == AlertStatus.OPEN),
        key=lambda alert: (
            _severity_rank_value(alert.severity),
            -alert.created_at.timestamp(),
        ),
    )
    critical_alert_count = sum(
        1 for alert in open_alerts if alert.severity == AlertSeverity.CRITICAL
    )

    return ProjectQuickViewSummaryResponse(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=project.name,
        code=project.code,
        description=project.description,
        project_type=project.project_type,
        status=project.status,
        phase=project_data["phase"],
        coherence_score=coherence_score,
        client_name=project_data.get("client_name"),
        open_alert_count=len(open_alerts),
        critical_alert_count=critical_alert_count,
        top_alerts=[
            ProjectQuickViewAlertResponse(
                id=alert.id,
                title=alert.title,
                severity=alert.severity.value
                if hasattr(alert.severity, "value")
                else str(alert.severity),
                status=alert.status.value if hasattr(alert.status, "value") else str(alert.status),
                created_at=alert.created_at,
            )
            for alert in open_alerts[:5]
        ],
        updated_at=project.updated_at,
    )


async def _authoritative_coherence_score(
    *,
    project_id: UUID,
    current_user: User,
    db: AsyncSession,
) -> float | None:
    """Read the canonical dashboard Score; never promote the legacy project column."""
    from src.coherence.router import get_coherence_dashboard

    summary = await get_coherence_dashboard(
        project_id=project_id,
        current_user=current_user,
        db=db,
    )
    return summary.coherence_score


def _apply_project_update(project: ProjectORM, updates: JsonDict) -> None:
    metadata = dict(_extract_project_metadata(project))
    for field in (
        "name",
        "code",
        "description",
        "project_type",
        "status",
        "estimated_budget",
        "currency",
    ):
        if field in updates:
            setattr(project, field, updates[field])

    if "phase" in updates:
        phase = updates["phase"]
        if phase is not None and not isinstance(phase, str):
            raise ValueError("Invalid project phase")
        project.project_phase = ProjectPhase(phase).value if phase is not None else None

    if PROJECT_METADATA_LOCATION_KEY in updates:
        metadata[PROJECT_METADATA_LOCATION_KEY] = updates[PROJECT_METADATA_LOCATION_KEY]
    if PROJECT_METADATA_CLIENT_NAME_KEY in updates:
        metadata[PROJECT_METADATA_CLIENT_NAME_KEY] = updates[PROJECT_METADATA_CLIENT_NAME_KEY]
    if PROJECT_METADATA_BUDGET_PLANNED_KEY in updates:
        metadata[PROJECT_METADATA_BUDGET_PLANNED_KEY] = updates[PROJECT_METADATA_BUDGET_PLANNED_KEY]

    metadata[PROJECT_METADATA_VERSION_KEY] = int(metadata.get(PROJECT_METADATA_VERSION_KEY, 1)) + 1
    project.metadata_json = metadata


async def _get_project_for_tenant(
    session: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
) -> ProjectORM | None:
    result = await session.execute(
        select(ProjectORM).where(
            ProjectORM.id == project_id,
            ProjectORM.tenant_id == tenant_id,
        )
    )
    return result.scalar_one_or_none()


def _not_implemented_subresource(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=detail,
    )


def _build_bulk_job_payload(
    *, total_items: int, status_value: str = "processing"
) -> dict[str, object]:
    return {
        "status": status_value,
        "percentage": 0 if total_items else 100,
        "processed_items": 0,
        "total_items": total_items,
        "eta_seconds": max(total_items, 1),
    }


# ===========================================
# HEALTH CHECK ENDPOINT (must be before /{project_id})
# ===========================================


@router.get("/health", summary="Projects Service Health Check")
async def health_check() -> dict[str, str]:
    """Health check endpoint (no authentication required)."""
    return {"status": "ok", "service": "projects"}


@router.get("/stats", summary="Project statistics")
async def get_project_stats(
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    """Return aggregate project statistics for current tenant."""
    async with get_session_with_tenant(current_user.tenant_id) as session:
        result = await session.execute(
            select(ProjectORM).where(ProjectORM.tenant_id == current_user.tenant_id)
        )
        tenant_projects = result.scalars().all()

    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for project in tenant_projects:
        status_value = project.status or "draft"
        type_value = project.project_type or "construction"
        by_status[status_value] = by_status.get(status_value, 0) + 1
        by_type[type_value] = by_type.get(type_value, 0) + 1

    return {
        "total_projects": len(tenant_projects),
        "by_status": by_status,
        "by_type": by_type,
    }


_project_locks: dict[UUID, asyncio.Lock] = {}


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    request: ProjectCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectResponse:
    """Create a new project for the current tenant (persisted to database)."""
    from sqlalchemy import select

    normalized_code = request.code.strip() if request.code else None

    async with get_session_with_tenant(current_user.tenant_id) as session:
        # Check for duplicate code in database
        if normalized_code is not None:
            existing_query = select(ProjectORM).where(
                ProjectORM.tenant_id == current_user.tenant_id,
                ProjectORM.code == normalized_code,
            )
            result = await session.execute(existing_query)
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Project code already exists",
                )

        # Create project in database
        project_id = uuid4()

        project_orm = ProjectORM(
            id=project_id,
            tenant_id=current_user.tenant_id,
            name=request.name,
            code=normalized_code,
            description=request.description,
            project_type=request.project_type,  # Pass as string, ORM handles conversion
            status="draft",
            project_phase=request.phase,
            estimated_budget=request.estimated_budget,
            currency=request.currency,
            metadata_json={
                PROJECT_METADATA_VERSION_KEY: 1,
                PROJECT_METADATA_LOCATION_KEY: request.location,
                PROJECT_METADATA_CLIENT_NAME_KEY: request.client_name,
                PROJECT_METADATA_BUDGET_PLANNED_KEY: request.budget_planned,
            },
        )
        if current_user.is_active and current_user.role in {UserRole.ADMIN, UserRole.USER}:
            # WP14: pin the authenticated creator and this one new UUID in
            # this transaction, not in mutable or copied project metadata.
            # The migration trigger writes receipt, grants and events atomically.
            await session.execute(
                text("SELECT set_config('app.project_creator_project_id', :p, true), "
                     "set_config('app.project_creator_user_id', :u, true)"),
                {"p": str(project_id), "u": str(current_user.id)},
            )
        session.add(project_orm)
        await session.commit()
        await session.refresh(project_orm)
        return _project_to_response(_project_orm_to_dict(project_orm))


@router.get("/{project_id}", response_model=ProjectDetailResponse)
async def get_project(
    project_id: UUID,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectDetailResponse:
    """
    Get project by ID.

    Returns 404 if project doesn't exist or belongs to another tenant.
    """

    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)
        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )
        project_data = _project_orm_to_dict(project)
        latest = await read_latest_project_failure(session, current_user.tenant_id, project_id)

    response.headers["ETag"] = f'"v{project_data["version"]}"'
    failure = ProjectProcessingFailure(document_id=latest[0], **latest[1].model_dump()) if latest else None
    return ProjectDetailResponse(**_project_to_response(project_data).model_dump(), processing_failure=failure)


@router.get("/{project_id}/summary", response_model=ProjectQuickViewSummaryResponse)
async def get_project_summary(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectQuickViewSummaryResponse:
    """Return a compact tenant-scoped project summary for the frontend quick-view sheet."""
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)
        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )

        alerts_result = await session.execute(
            select(Alert)
            .where(
                Alert.project_id == project_id,
                Alert.status == AlertStatus.OPEN,
            )
            .order_by(_severity_rank_expression(), Alert.created_at.desc())
        )
        alerts = list(alerts_result.scalars().all())
        coherence_score = await _authoritative_coherence_score(
            project_id=project_id,
            current_user=current_user,
            db=session,
        )

    return _build_project_quick_view_summary(
        project=project,
        alerts=alerts,
        coherence_score=coherence_score,
    )


@router.get("", response_model=ProjectListResponse)
async def list_projects(
    current_user: Annotated[User, Depends(get_current_user)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: str | None = None,
    search: str | None = None,
    project_type: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> ProjectListResponse:
    """
    List all projects for the current tenant.

    Filters by tenant_id automatically. Reads from database.
    """
    async with get_session_with_tenant(current_user.tenant_id) as session:
        # Build base query filtered by tenant
        query = select(ProjectORM).where(ProjectORM.tenant_id == current_user.tenant_id)

        # Apply status filter
        if status is not None:
            query = query.where(ProjectORM.status == status)

        if project_type is not None:
            query = query.where(ProjectORM.project_type == project_type)

        # Apply search filter
        if search:
            needle = f"%{search.lower()}%"
            query = query.where(
                (func.lower(ProjectORM.name).like(needle))
                | (func.lower(ProjectORM.description).like(needle))
                | (func.lower(ProjectORM.code).like(needle))
            )

        if created_after is not None:
            query = query.where(ProjectORM.created_at >= created_after)

        if created_before is not None:
            query = query.where(ProjectORM.created_at <= created_before)

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await session.execute(count_query)
        total = total_result.scalar() or 0

        # Pagination
        page = max(1, page)
        page_size = max(1, page_size)
        total_pages = max(1, (total + page_size - 1) // page_size)
        offset = (page - 1) * page_size

        # Apply pagination and fetch
        query = query.order_by(ProjectORM.created_at.desc()).offset(offset).limit(page_size)
        result = await session.execute(query)
        projects = result.scalars().all()

        # Convert to response
        items = [
            ProjectResponse(
                **_project_orm_to_dict(p),
            )
            for p in projects
        ]

        return ProjectListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )


@router.put("/{project_id}", response_model=ProjectResponse)
async def put_project(
    project_id: UUID,
    updates: ProjectUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectResponse | JSONResponse:
    """Update an existing project (legacy PUT contract)."""
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)
        if not project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

        if updates.code:
            result = await session.execute(
                select(ProjectORM).where(
                    ProjectORM.tenant_id == current_user.tenant_id,
                    ProjectORM.id != project_id,
                    func.lower(ProjectORM.code) == updates.code.strip().lower(),
                )
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Project code already exists",
                )

        _apply_project_update(
            project,
            updates.model_dump(exclude_unset=True, exclude={"expected_version"}),
        )
        await session.commit()
        await session.refresh(project)
        return _project_to_response(_project_orm_to_dict(project))


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    updates: ProjectUpdateRequest,
    request: RequestType,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectResponse | JSONResponse:
    """
    Update project.

    Returns 404 if project doesn't exist or belongs to another tenant.
    """
    project_lock = _project_locks.setdefault(project_id, asyncio.Lock())
    async with project_lock, get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)

        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )

        current_version = int(
            _extract_project_metadata(project).get(PROJECT_METADATA_VERSION_KEY, 1)
        )

        if_match = request.headers.get("If-Match")
        update_data = updates.model_dump(exclude_unset=True)
        expected_version = update_data.get("expected_version")
        if expected_version is None and if_match is None:
            raise HTTPException(
                status_code=status.HTTP_428_PRECONDITION_REQUIRED,
                detail="Missing If-Match or expected_version precondition",
            )

        idempotency_key = request.headers.get("Idempotency-Key")
        seen_keys: set[tuple[str, str, str, str]] = getattr(
            request.app.state,
            "project_idempotency_seen",
            set(),
        )
        if not hasattr(request.app.state, "project_idempotency_seen"):
            request.app.state.project_idempotency_seen = seen_keys
        key: tuple[str, str, str, str] | None = None
        if idempotency_key:
            key = (
                str(current_user.tenant_id),
                str(project_id),
                "PATCH",
                idempotency_key,
            )
            if key in seen_keys:
                return JSONResponse(
                    status_code=status.HTTP_409_CONFLICT,
                    content={"detail": {"code": "DUPLICATE_REQUEST"}},
                )

        if expected_version is not None and int(expected_version) > current_version:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"detail": {"code": "CONCURRENT_MODIFICATION"}},
            )

        if if_match is not None:
            current_tag = f'"v{current_version}"'
            if if_match != current_tag:
                raise HTTPException(
                    status_code=status.HTTP_412_PRECONDITION_FAILED,
                    detail="Precondition failed",
                )

        if expected_version is not None and int(expected_version) != current_version:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"detail": {"code": "CONCURRENT_MODIFICATION"}},
            )

        if "code" in update_data and update_data["code"]:
            result = await session.execute(
                select(ProjectORM).where(
                    ProjectORM.tenant_id == current_user.tenant_id,
                    ProjectORM.id != project_id,
                    func.lower(ProjectORM.code) == str(update_data["code"]).strip().lower(),
                )
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Project code already exists",
                )

        _apply_project_update(
            project, {k: v for k, v in update_data.items() if k != "expected_version"}
        )
        await session.commit()
        await session.refresh(project)

        if idempotency_key and key is not None:
            seen_keys.add(key)

        project_data = _project_orm_to_dict(project)
        response.headers["ETag"] = f'"v{project_data["version"]}"'
        return _project_to_response(project_data)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """
    Delete project.

    Returns 404 if project doesn't exist or belongs to another tenant.
    """
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)

        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )

        await session.delete(project)
        try:
            await session.commit()
        except IntegrityError as exc:
            # The append-only grant/creator history already forbids physical
            # deletion. B2 makes that constraint relevant to new projects.
            constraint = getattr(exc.orig, "constraint_name", None) or getattr(
                getattr(exc.orig, "__cause__", None), "constraint_name", None
            )
            if constraint not in {"fk_prg_project", "fk_prcr_project"}:
                raise
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Project has review grant history; archive it instead.",
            ) from None


@router.patch("/{project_id}/status", response_model=ProjectResponse)
async def update_project_status(
    project_id: UUID,
    new_status: str,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectResponse:
    """Update only project status."""
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)
        if not project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

        project.status = new_status
        metadata = dict(_extract_project_metadata(project))
        metadata[PROJECT_METADATA_VERSION_KEY] = (
            int(metadata.get(PROJECT_METADATA_VERSION_KEY, 1)) + 1
        )
        project.metadata_json = metadata
        await session.commit()
        await session.refresh(project)
        return _project_to_response(_project_orm_to_dict(project))


# NOTE: Document upload endpoint moved to src/documents/adapters/http/router.py
# The real implementation handles file storage, database record creation,
# and queues processing jobs via Celery.


# ===========================================
# BULK OPERATIONS ENDPOINTS (for TS-E2E-FLW-BLK-001)
# GREEN PHASE: Minimal "Fake It" implementation
# ===========================================


class BulkDocumentItem(BaseModel):
    """Single document in bulk upload."""

    filename: str
    document_type: str
    file_data: str


class BulkDocumentRequest(BaseModel):
    """Bulk document upload request."""

    documents: list[BulkDocumentItem]


class BulkExportRequest(BaseModel):
    """Bulk export request."""

    format: Literal["json", "csv", "xlsx", "zip"]
    include: list[str] = Field(default_factory=list)


@router.post(
    "/{project_id}/documents/bulk",
    status_code=202,
    summary="Bulk Upload Documents",
    description="""
    Upload multiple documents for processing.

    **For TS-E2E-FLW-BLK-001 E2E tests.**

    Processes up to 100 documents in a single request.
    Returns summary of accepted/failed documents.
    """,
)
async def bulk_upload_documents(
    project_id: UUID,
    request: BulkDocumentRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    """
    Bulk upload documents.

    GREEN PHASE implementation using "Fake It" pattern.

    Args:
        project_id: UUID of the project
        request: Bulk upload request with list of documents
        current_user: Authenticated user

    Returns:
        Summary of accepted/failed documents

    Raises:
        404: Project not found or belongs to another tenant
    """
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)

    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    document_ids = [str(uuid4()) for _ in request.documents]

    return {
        "project_id": str(project_id),
        "accepted_count": len(request.documents),
        "failed_count": 0,
        "document_ids": document_ids,
        "status": "accepted",
    }


@router.post(
    "/{project_id}/export",
    status_code=202,
    summary="Export Project Data",
    description="""
    Export complete project data in various formats.

    **For TS-E2E-FLW-BLK-001 E2E tests.**

    Supports formats: json, csv, xlsx, zip
    Includes: documents, wbs, alerts, coherence, etc.
    """,
)
async def export_project_data(
    project_id: UUID,
    request: BulkExportRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    """
    Export project data.

    GREEN PHASE implementation using "Fake It" pattern.

    Args:
        project_id: UUID of the project
        request: Export request with format and includes
        current_user: Authenticated user

    Returns:
        Export job ID and status

    Raises:
        404: Project not found or belongs to another tenant
    """
    async with get_session_with_tenant(current_user.tenant_id) as session:
        project = await _get_project_for_tenant(session, project_id, current_user.tenant_id)

    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    export_id = str(uuid4())
    register_job(
        export_id,
        _build_bulk_job_payload(total_items=max(len(request.include), 1)),
        tenant_id=require_tenant_id(current_user.tenant_id),
    )

    return {
        "export_id": export_id,
        "job_id": export_id,
        "status": "processing",
        "format": request.format,
        "include": request.include,
    }


class ProjectWBSNode(BaseModel):
    """A procurement WBS item as served by GET /projects/{project_id}/wbs, with its subtree."""

    id: str
    project_id: str
    code: str
    name: str
    level: int
    description: str | None = None
    parent_code: str | None = None
    item_type: str | None = None
    budget_allocated: float | None = None
    budget_spent: float
    planned_start: str | None = Field(None, description="ISO 8601 timestamp as stored")
    planned_end: str | None = Field(None, description="ISO 8601 timestamp as stored")
    actual_start: str | None = Field(None, description="ISO 8601 timestamp as stored")
    actual_end: str | None = Field(None, description="ISO 8601 timestamp as stored")
    source_clause_id: str | None = None
    version: int
    metadata: dict[str, Any]
    children: list["ProjectWBSNode"]


class ProjectWBSCoverage(BaseModel):
    """Evidence coverage over every WBS item of the project (not only roots).

    The descriptive counts cover every live row, approved or not; only ``approved_scope_items``
    is approved scope (PC-2a.3). Dates and budgets on WBS rows are never Schedule / Cost authority.
    """

    total_items: int
    items_with_budget: int
    items_with_dates: int
    items_with_alerts: int
    completion_average: float
    approved_scope_items: int = Field(
        default=0, description="Items of the current approved WBS baseline (0 unless the WBS is approved)."
    )
    unapproved_legacy_items: int = Field(
        default=0, description="LEGACY_UNGOVERNED items: readable, never counted as approved scope."
    )


class ProjectWBSAuthority(BaseModel):
    """The project WBS authority from the single resolver (PC-2a.3 / ADR-029)."""

    state: Literal["NO_WBS", "LEGACY_UNGOVERNED", "APPROVED_BASELINE"]
    display_state: Literal["NO_WBS", "DRAFT_ONLY", "LEGACY_UNGOVERNED", "APPROVED_BASELINE"]
    approved: bool = Field(..., description="True only for an approved baseline: the canonical project scope.")
    scope_label: str = Field(..., description='e.g. "Approved WBS Baseline #2" or "Unapproved / Legacy WBS".')
    baseline_id: str | None = None
    baseline_no: int | None = None
    tree_digest: str | None = None
    applied_at: str | None = Field(None, description="ISO 8601 timestamp of the current baseline's apply")
    draft_exists: bool = Field(
        ..., description="An open change set exists; it never replaces the current scope until approved."
    )
    dates_schedule_authority: bool = Field(
        default=False, description="Always false: WBS planned/actual dates are not Schedule authority."
    )
    budget_cost_authority: bool = Field(
        default=False, description="Always false: WBS budget_allocated / budget_spent are not Cost authority."
    )


class ProjectWBSResponse(BaseModel):
    """Live WBS rows with nested children, qualified by the project's WBS authority."""

    project_id: str
    items: list[ProjectWBSNode]
    coverage: ProjectWBSCoverage
    alerts: list[dict[str, Any]]
    total_items: int
    authority: ProjectWBSAuthority


@router.get(
    "/{project_id}/wbs",
    response_model=ProjectWBSResponse,
    summary="Get Project WBS Tree",
    description="""
    Returns WBS (Work Breakdown Structure) tree for a project.

    Uses procurement WBS items for real data.

    Returns:
    - Hierarchical WBS tree with children
    """,
)
async def get_project_wbs(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    """Get WBS tree for project."""
    async with get_session_with_tenant(current_user.tenant_id) as session:
        return await build_project_wbs_view(session, project_id, require_tenant_id(current_user.tenant_id))
