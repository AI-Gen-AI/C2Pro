"""Daily maintenance task; explicit clock override only in controlled pilots."""

from __future__ import annotations

import inspect
import os
from datetime import date
from uuid import UUID

from sqlalchemy import select, text

from src.alerts.adapters.persistence.contract_deadlines import current_date, reevaluate_project
from src.core.database import get_raw_session, init_db
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app
from src.projects.adapters.persistence.models import ProjectORM


def resolve_as_of(value: str | None) -> date:
    if value is not None:
        if os.getenv("C2PRO_ALLOW_AS_OF_OVERRIDE") != "1":
            raise ValueError("as_of override disabled")
        return date.fromisoformat(value)
    return current_date()


async def _reevaluate_deadlines(as_of: date, project_id: UUID | None) -> dict[str, int | str]:
    initialized = init_db()
    if inspect.isawaitable(initialized):
        await initialized
    async with get_raw_session() as session:
        query = select(ProjectORM.id, ProjectORM.tenant_id)
        if project_id is not None:
            query = query.where(ProjectORM.id == project_id)
        else:
            query = query.where(ProjectORM.status == "active")
        projects = (await session.execute(query)).all()
    total = 0
    for pid, tenant_id in projects:
        async with get_raw_session() as session:
            await session.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
            total += await reevaluate_project(session, tenant_id, pid, as_of)
            await session.commit()
    return {"projects": len(projects), "deadlines": total, "as_of": as_of.isoformat()}


@celery_app.task(name="alerts.reevaluate_deadlines")
def reevaluate_deadlines(
    as_of: str | None = None,
    project_id: str | None = None,
) -> dict[str, int | str]:
    return run_async_db_task(
        _reevaluate_deadlines(resolve_as_of(as_of), UUID(project_id) if project_id else None)
    )
