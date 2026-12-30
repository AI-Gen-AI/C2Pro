"""ADR-037 D2 on the migrated PostgreSQL schema, including atomic retirement and FORCE RLS."""

from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.core.auth.models import User
from src.core.exceptions import C2ProException
from src.wbs.adapters.http.governed_change_router import WBSDecisionRequest, approve_wbs_change_set
from src.wbs.application.governed_change_service import AddNode, NodeSpec, RemoveNode
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _project, _scope
from tests.modules.integration.test_pc2a2_wbs_governed_apply import (
    _baseline_one,
    _cmd,
    _new,
    _rev,
    _submit,
    _svc,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]
_INSERT = """
    INSERT INTO procurement_packages (id, tenant_id, project_id, reference, name, wbs_node_id)
    VALUES (:id, :tenant, :project, :reference, 'Purchase package', :node)
"""


async def test_procurement_rejects_unapproved_links_and_applies_only_with_explicit_reassignment() -> None:
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    dsn = SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(dsn)
    session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "20261223_0002")
        async with session() as db:
            scope = await _scope(db)
            other = await _scope(db)
            other_project = await _project(db, scope.tenant)
            pending = await _new(db, scope)
            draft_only = (await _cmd(db, scope, pending, AddNode(NodeSpec("Draft only", "9")))).node_ids[0]
            package_id = uuid4()
            params = {
                "id": package_id, "tenant": scope.tenant, "project": scope.project,
                "reference": "BUY-01", "node": draft_only,
            }
            for node in (draft_only, uuid4()):
                with pytest.raises(DBAPIError, match="PROCUREMENT_APPROVED_WBS_NODE_REQUIRED"):
                    async with db.begin_nested():
                        await db.execute(text(_INSERT), {**params, "node": node})
            await db.commit()
            _, nodes, first = await _baseline_one(db, scope)
            _, foreign_nodes, _ = await _baseline_one(db, other)
            for bad in (
                {"node": draft_only}, {"node": foreign_nodes["2"]},
                {"node": nodes["2"], "project": other_project},
            ):
                with pytest.raises(DBAPIError, match="PROCUREMENT_APPROVED_WBS_NODE_REQUIRED"):
                    async with db.begin_nested():
                        await db.execute(text(_INSERT), {**params, **bad})
            await db.execute(text(_INSERT), {**params, "node": nodes["2"]})
            await db.execute(text("UPDATE procurement_packages SET name='Renamed' WHERE id=:id"), params)
            await db.commit()
            assert await db.scalar(text("SELECT link_revision FROM procurement_packages WHERE id=:id"), params) == 1

            change_set = await _new(db, scope, "Retire linked node")
            await _cmd(db, scope, change_set, RemoveNode(nodes["2"]))
            new_node = (await _cmd(db, scope, change_set, AddNode(NodeSpec("Replacement", "3")))).node_ids[0]
            digest = await _submit(db, scope, change_set)
            approve = {
                "project_id": scope.project, "change_set_id": change_set, "tenant_id": scope.tenant,
                "actor": scope.admin, "expected_revision": await _rev(db, change_set), "expected_digest": digest,
            }
            with pytest.raises(C2ProException) as conflict:
                await approve_wbs_change_set(
                    project_id=scope.project, change_set_id=change_set,
                    body=WBSDecisionRequest(expected_revision=approve["expected_revision"], expected_digest=digest),
                    current_user=await db.get(User, scope.admin.user_id), service=_svc(db),
                )
            assert conflict.value.status_code == 409
            assert conflict.value.code == "PROCUREMENT_WBS_REASSIGNMENT_REQUIRED"
            assert await db.scalar(text("SELECT id FROM wbs_nodes WHERE id=:node"), {"node": nodes["2"]}) == nodes["2"]
            assert await db.scalar(text("SELECT link_revision FROM procurement_packages WHERE id=:id"), params) == 1

            applied = await _svc(db).approve(**approve)
            # Explicit target may be a new node of this exact approved result, in the same transaction.
            await db.execute(text("UPDATE procurement_packages SET wbs_node_id=:node WHERE id=:id"),
                             {**params, "node": new_node})
            await db.commit()
            history = (await db.execute(text("""
                SELECT link_revision, baseline_id, wbs_node_id FROM procurement_package_wbs_history
                WHERE package_id = :id ORDER BY link_revision
            """), params)).all()
            assert history == [(1, first.baseline_id, nodes["2"]), (2, applied.baseline_id, new_node)]
            with pytest.raises(DBAPIError, match="PROCUREMENT_APPROVED_WBS_NODE_REQUIRED"):
                async with db.begin_nested():
                    await db.execute(text(_INSERT), {**params, "id": uuid4(), "reference": "BUY-02", "node": nodes["2"]})
            await db.rollback()
            await _probe_rls(scope.tenant, other.tenant)
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def _probe_rls(owner, outsider) -> None:
    assert SCRATCH_DSN
    conn = await asyncpg.connect(SCRATCH_DSN)
    tables = ("procurement_packages", "procurement_package_wbs_history")
    try:
        async with conn.transaction():
            await conn.execute("CREATE ROLE procurement_rls_probe NOLOGIN NOBYPASSRLS")
            await conn.execute("GRANT USAGE ON SCHEMA public TO procurement_rls_probe")
            for table in tables:
                flags = await conn.fetchrow(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = $1::regclass", table)
                assert tuple(flags) == (True, True)
                await conn.execute(f"GRANT SELECT, UPDATE ON public.{table} TO procurement_rls_probe")
            await conn.execute("SET LOCAL ROLE procurement_rls_probe")
            for tenant, expected in (("", (0, 0)), (str(outsider), (0, 0)), (str(owner), (1, 2))):
                await conn.execute("SELECT set_config('app.current_tenant', $1, true)", tenant)
                assert tuple([await conn.fetchval(f"SELECT count(*) FROM public.{table}") for table in tables]) == expected
            await conn.execute("SELECT set_config('app.current_tenant', $1, true)", str(outsider))
            assert await conn.execute("UPDATE procurement_packages SET name='Not allowed'") == "UPDATE 0"
            await conn.execute("RESET ROLE")
            for table in tables:
                await conn.execute(f"REVOKE ALL ON public.{table} FROM procurement_rls_probe")
            await conn.execute("REVOKE USAGE ON SCHEMA public FROM procurement_rls_probe")
            await conn.execute("DROP ROLE procurement_rls_probe")
    finally:
        await conn.close()
