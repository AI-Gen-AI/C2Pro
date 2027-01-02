"""TS-JV1-RACI-WBS-TARGET-001: eligible targets are approved work packages, not live WBS drafts."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.stakeholders.adapters.persistence.raci_wbs_target import lock_current_raci_work_package
from tests.integration.product_control.test_adr025_canonical_wbs_migrated_schema import (
    DSN,
    _project,
    session,  # noqa: F401 - migrated PostgreSQL transaction fixture
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="requires migrated PostgreSQL (C2PRO_MIGRATED_TEST_DSN)"),
]


async def _snapshot(
    db: AsyncSession,
    tenant: UUID,
    project: UUID,
    number: int,
    marked_nodes: list[tuple[UUID, str]],
    parent: UUID | None = None,
) -> UUID:
    baseline = uuid4()
    values = {
        "b": baseline,
        "t": tenant,
        "p": project,
        "n": number,
        "c": uuid4(),
        "parent": parent,
        "actor": uuid4(),
        "digest": "sha256:" + "0" * 64,
        "count": len(marked_nodes),
    }
    await db.execute(
        text("""
        INSERT INTO public.wbs_baselines (id, tenant_id, project_id, baseline_no, parent_baseline_id,
            source_change_set_id, tree_digest, change_set_digest, node_count, approved_by, approved_by_kind)
        VALUES (:b, :t, :p, :n, :parent, :c, :digest, :digest, :count, :actor, 'human')
    """),
        values,
    )
    for index, (node, control) in enumerate(marked_nodes, 1):
        await db.execute(
            text("""
            INSERT INTO public.wbs_baseline_nodes (baseline_id, node_id, tenant_id, project_id, sort_order,
                code, name, control_level)
            VALUES (:b, :node, :t, :p, :idx, :code, 'Nodo sintético', :level)
        """),
            {**values, "node": node, "idx": index, "code": str(index), "level": control},
        )
    return baseline


async def test_only_current_scoped_work_packages_are_eligible(session: AsyncSession) -> None:
    tenant, project = await _project(session)
    foreign_tenant, foreign_project = await _project(session)
    still_approved, retired, control_account, foreign = (uuid4() for _ in range(4))
    # Synthetic fixture only. Insert immutable snapshots out of band, then switch back to normal
    # replication role and a non-owner query role to evaluate the real RLS read and project lock.
    await session.execute(text("SET LOCAL session_replication_role = replica"))
    first = await _snapshot(
        session, tenant, project, 1, [(still_approved, "work_package"), (retired, "work_package")]
    )
    baseline = await _snapshot(
        session,
        tenant,
        project,
        2,
        [(still_approved, "work_package"), (control_account, "control_account")],
        parent=first,
    )
    await _snapshot(session, foreign_tenant, foreign_project, 1, [(foreign, "work_package")])
    await session.execute(text("SET LOCAL session_replication_role = DEFAULT"))
    await session.execute(
        text("CREATE ROLE c2pro_raci_target_probe NOLOGIN NOSUPERUSER NOBYPASSRLS")
    )
    await session.execute(
        text("GRANT SELECT, UPDATE ON public.projects TO c2pro_raci_target_probe")
    )
    await session.execute(
        text(
            "GRANT SELECT ON public.wbs_baselines, public.wbs_baseline_nodes TO c2pro_raci_target_probe"
        )
    )
    await session.execute(text("SET LOCAL ROLE c2pro_raci_target_probe"))
    await session.execute(
        text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)}
    )
    assert (
        await lock_current_raci_work_package(
            session, tenant_id=tenant, project_id=project, node_id=still_approved
        )
        == baseline
    )
    for missing in (retired, control_account, foreign, uuid4()):
        assert (
            await lock_current_raci_work_package(
                session, tenant_id=tenant, project_id=project, node_id=missing
            )
            is None
        )
    assert (
        await lock_current_raci_work_package(
            session, tenant_id=foreign_tenant, project_id=foreign_project, node_id=foreign
        )
        is None
    )
