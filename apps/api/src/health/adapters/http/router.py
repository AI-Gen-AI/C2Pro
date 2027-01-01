"""TS-UD-HEALTH-018-006 - Project-scoped health vector API."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session_with_tenant
from src.core.tenants.types import TenantId, require_tenant_id
from src.health.application.approved_revision_assessment import enqueue_if_pending
from src.health.application.b10_scoring import (
    expire_snapshot_forecasts,
    score_b10,
    snapshot_cutoff,
    unassessed_historical_b10,
)
from src.health.application.health_engine import assemble_health_vector
from src.health.domain.b10 import B10Inputs
from src.health.domain.health_vector import (
    HealthBand,
    HealthDimension,
    HealthNullReason,
    HealthSignal,
    HealthVector,
)
from src.projects.adapters.persistence.project_repository import SQLAlchemyProjectRepository
from src.projects.ports.project_repository import ProjectRepository
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)
from src.temporal.ports.project_snapshot_repository import IProjectSnapshotRepository

router = APIRouter(prefix="/projects", tags=["project-health"])


async def get_snapshot_repository(
    current_user: Annotated[User, Depends(get_current_user)],
) -> AsyncGenerator[IProjectSnapshotRepository, None]:
    async with get_session_with_tenant(current_user.tenant_id) as session:
        yield SqlAlchemyProjectSnapshotRepository(session)


async def get_project_repository(
    current_user: Annotated[User, Depends(get_current_user)],
) -> AsyncGenerator[ProjectRepository, None]:
    async with get_session_with_tenant(current_user.tenant_id) as session:
        yield SQLAlchemyProjectRepository(session)


@router.get(
    "/{project_id}/health",
    response_model=HealthVector,
    summary="Get latest project health vector",
    responses={
        404: {
            "description": (
                "Project not found, or it belongs to another tenant. The two are "
                "deliberately indistinguishable so the response cannot be used to "
                "probe which project ids exist."
            )
        }
    },
)
async def get_project_health(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    repository: Annotated[IProjectSnapshotRepository, Depends(get_snapshot_repository)],
    projects: Annotated[ProjectRepository, Depends(get_project_repository)],
) -> HealthVector:
    """Return latest tenant-scoped project HealthVector or honest insufficient data.

    A project the caller cannot see is a 404, exactly as ``GET /projects/{project_id}``
    and its siblings behave: "not found" covers both "does not exist" and "belongs to
    another tenant", so the response never reveals which. Returning 200 with an empty
    vector would make an authorization failure indistinguishable from a real project
    that simply has no snapshot yet — and "no data" is a legitimate answer only for a
    project the caller actually owns.
    """

    tenant_id = require_tenant_id(current_user.tenant_id)
    if not await projects.exists_by_id(project_id, tenant_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    snapshot = await repository.latest(project_id, tenant_id)
    # Read-only apart from this: an approved revision without its assessment is (re)enqueued, and the
    # answer tells us whether the coverage in the snapshot belongs to a superseded approval.
    superseded_coverage = await enqueue_if_pending(project_id, tenant_id, snapshot)
    if snapshot is None:
        return _insufficient_data_vector(project_id, tenant_id)
    vector = HealthVector.model_validate(snapshot.health_vector)
    if superseded_coverage:
        vector = _without_superseded_coverage(vector)
    if vector.b10 is not None:
        return vector.model_copy(
            update={"b10": expire_snapshot_forecasts(vector.b10, now=datetime.now(UTC))}
        )
    return vector.model_copy(update={"b10": unassessed_historical_b10(snapshot.captured_at)})


def _without_superseded_coverage(vector: HealthVector) -> HealthVector:
    """Drop a coverage assessed for an earlier approval, keeping every other Health datum.

    After approving a revision its assessment runs on the worker. Until it lands, the snapshot still
    carries the previous revision's coverage; presenting it as current would let a decision rest on
    evidence about a different revision. The rest of the vector (dimensions, composite, b10) is the
    project's own and is returned untouched.
    """
    return vector.model_copy(
        update={
            "single_document_coverage": None,
            "single_document_evidence_granularity": None,
            "single_document_classification_method_version": None,
        }
    )


def _insufficient_data_vector(project_id: UUID, tenant_id: TenantId) -> HealthVector:
    vector = assemble_health_vector(
        project_id,
        tenant_id,
        signals=[
            _unknown_signal(HealthDimension.CONTRACT, "no health snapshot available"),
            _unknown_signal(HealthDimension.RISK, "no health snapshot available"),
            _unknown_signal(HealthDimension.DOCUMENTATION, "no health snapshot available"),
            _unknown_signal(HealthDimension.GOVERNANCE, "no health snapshot available"),
        ],
        prior_composite=None,
    )
    return vector.model_copy(
        update={
            "b10": score_b10(B10Inputs(), cutoff=snapshot_cutoff(vector.computed_at)),
        }
    )


def _unknown_signal(dimension: HealthDimension, reason: str) -> HealthSignal:
    return HealthSignal(
        dimension=dimension,
        score=None,
        band=HealthBand.UNKNOWN,
        confidence=0.0,
        missing_data=[reason],
        null_reason=HealthNullReason.INSUFFICIENT_EVIDENCE,
    )


__all__ = ["get_snapshot_repository", "router"]
