"""A17 task on the existing worker; no periodic scheduler or new store."""
from uuid import UUID

from src.coherence.application.approved_evaluation import ApprovedRevision, run_evaluation
from src.core.database import get_session_with_tenant, init_db
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app


async def _run(project: UUID, tenant: UUID, approval: ApprovedRevision) -> str:
    await init_db()
    async with get_session_with_tenant(tenant) as db:
        return await run_evaluation(db, project, tenant, approval)


@celery_app.task(name="coherence.evaluate_approved_revision", acks_late=True)
def evaluate_approved_revision(
    project_id: str, tenant_id: str, approved_revision_id: str, artifact_id: str,
) -> str:
    return run_async_db_task(_run(
        UUID(project_id), UUID(tenant_id),
        ApprovedRevision(UUID(approved_revision_id), UUID(artifact_id)),
    ))
