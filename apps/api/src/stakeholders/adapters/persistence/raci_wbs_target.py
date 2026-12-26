"""TS-JV1-RACI-WBS-TARGET-001: verify and pin the approved work package for a row edit."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.tenants.types import require_tenant_id

_LOCK_PROJECT = text("""
    SELECT id FROM public.projects WHERE tenant_id = :tenant AND id = :project FOR KEY SHARE
""")
_CURRENT_PACKAGE = text("""
    WITH current_baseline AS (
        SELECT id FROM public.wbs_baselines WHERE tenant_id = :tenant AND project_id = :project
        ORDER BY baseline_no DESC LIMIT 1
    )
    SELECT n.baseline_id FROM current_baseline b
    JOIN public.wbs_baseline_nodes n ON n.baseline_id = b.id
    WHERE n.tenant_id = :tenant AND n.project_id = :project AND n.node_id = :node
        AND n.control_level = 'work_package'
""")


async def lock_current_raci_work_package(
    db: AsyncSession, *, tenant_id: UUID, project_id: UUID, node_id: UUID
) -> UUID | None:
    """Return the scoped node's current approved baseline or no eligible target.

    Call in the authorized row-edit transaction. This uses the lock that conflicts with
    the governed WBS apply, and then reads the current snapshot in another statement.
    The caller owns the transaction and must keep the lock through its row write. A lock
    timeout is an error, not a reason to use an unpinned read or live draft rows.
    """
    scope = {"tenant": require_tenant_id(tenant_id), "project": project_id}
    if await db.scalar(_LOCK_PROJECT, scope) is None:
        return None
    return cast(UUID | None, await db.scalar(_CURRENT_PACKAGE, {**scope, "node": node_id}))
