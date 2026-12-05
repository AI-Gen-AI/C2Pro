"""Health assessment of the approved revision, on the existing worker (same shape as A17)."""
from uuid import UUID

from src.coherence.application.approved_evaluation import ApprovedRevision
from src.core.database import get_session_with_tenant, init_db
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app
from src.health.application.approved_revision_assessment import run_assessment


async def _run(project: UUID, tenant: UUID, approval: ApprovedRevision) -> str:
    await init_db()
    async with get_session_with_tenant(tenant) as db:
        return await run_assessment(db, project, tenant, approval)


@celery_app.task(name="health.assess_approved_revision", acks_late=True)
def assess_approved_revision(
    project_id: str, tenant_id: str, approved_revision_id: str, artifact_id: str,
) -> str:
    return run_async_db_task(_run(
        UUID(project_id), UUID(tenant_id),
        ApprovedRevision(UUID(approved_revision_id), UUID(artifact_id)),
    ))
