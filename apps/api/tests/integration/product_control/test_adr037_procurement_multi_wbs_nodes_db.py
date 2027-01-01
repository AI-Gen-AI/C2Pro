"""Several approved WBS nodes per purchase package on the migrated PostgreSQL schema."""

from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.wbs.application.governed_change_service import RemoveNode
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import (
    _project,
    _scope,
)
from tests.modules.integration.test_pc2a2_wbs_governed_apply import (
    _approve,
    _baseline_one,
    _cmd,
    _new,
    _submit,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]

_INSERT_PACKAGE = """
    INSERT INTO procurement_packages (id, tenant_id, project_id, reference, name, wbs_node_id)
    VALUES (:id, :tenant, :project, :reference, 'Purchase package', :node)
"""
_INSERT_LINK = """
    INSERT INTO procurement_package_wbs_nodes
        (tenant_id, project_id, package_id, wbs_node_id, linked_baseline_id, position)
    VALUES (:tenant, :project, :id, :node, :baseline, :position)
"""
_SET = """
    SELECT wbs_node_id, linked_baseline_id, position
      FROM procurement_package_wbs_nodes WHERE package_id = :id
     ORDER BY position
"""


async def test_package_keeps_an_ordered_set_of_approved_wbs_nodes() -> None:
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "20261230_0001")
        async with session() as db:
            scope = await _scope(db)
            other = await _scope(db)
            other_project = await _project(db, scope.tenant)
            await db.commit()
            _, nodes, first = await _baseline_one(db, scope)
            _, foreign_nodes, foreign_baseline = await _baseline_one(db, other)
            package_id = uuid4()
            params = {
                "id": package_id,
                "tenant": scope.tenant,
                "project": scope.project,
                "reference": "BUY-MULTI-01",
            }
            await db.execute(text(_INSERT_PACKAGE), {**params, "node": nodes["1.2"]})
            await db.commit()
            # The mandatory single link stays the first element of the set.
            assert (await db.execute(text(_SET), params)).all() == [(nodes["1.2"], first.baseline_id, 1)]

            await db.execute(
                text(_INSERT_LINK),
                {**params, "node": nodes["2"], "baseline": first.baseline_id, "position": 2},
            )
            await db.commit()
            assert (await db.execute(text(_SET), params)).all() == [
                (nodes["1.2"], first.baseline_id, 1),
                (nodes["2"], first.baseline_id, 2),
            ]

            # A node outside the package baseline, a foreign project and a repeated position fail closed.
            for bad in (
                {**params, "node": foreign_nodes["2"], "baseline": foreign_baseline.baseline_id, "position": 3},
                {**params, "node": nodes["2"], "project": other_project, "baseline": first.baseline_id, "position": 3},
                {**params, "node": nodes["1.1"], "baseline": first.baseline_id, "position": 1},
            ):
                with pytest.raises(DBAPIError):
                    async with db.begin_nested():
                        await db.execute(text(_INSERT_LINK), bad)
            await db.rollback()
            assert len((await db.execute(text(_SET), params)).all()) == 2

            # Moving the mandatory link replaces the first element and keeps the rest ordered.
            await db.execute(
                text("UPDATE procurement_packages SET wbs_node_id = :node WHERE id = :id"),
                {**params, "node": nodes["1.1"]},
            )
            await db.commit()
            assert (await db.execute(text(_SET), params)).all() == [
                (nodes["1.1"], first.baseline_id, 1),
                (nodes["2"], first.baseline_id, 2),
            ]
            assert await db.scalar(
                text("SELECT count(*) FROM procurement_package_wbs_history WHERE package_id = :id"), params
            ) == 2

            await _probe_links_rls(scope.tenant, other.tenant, expected=2)
            # The set disappears with its package.
            await db.execute(text("DELETE FROM procurement_packages WHERE id = :id"), params)
            await db.commit()
            assert (await db.execute(text(_SET), params)).all() == []
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def test_downgrade_refuses_to_drop_extra_links() -> None:
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "20261230_0001")
        async with session() as db:
            scope = await _scope(db)
            await db.commit()
            _, nodes, first = await _baseline_one(db, scope)
            params = {
                "id": uuid4(),
                "tenant": scope.tenant,
                "project": scope.project,
                "reference": "BUY-MULTI-02",
            }
            await db.execute(text(_INSERT_PACKAGE), {**params, "node": nodes["1.2"]})
            await db.execute(
                text(_INSERT_LINK),
                {**params, "node": nodes["2"], "baseline": first.baseline_id, "position": 2},
            )
            await db.commit()
        with pytest.raises(Exception, match="more than one WBS node"):
            _alembic("downgrade", "20261223_0005")
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def _probe_links_rls(owner, outsider, *, expected: int) -> None:
    assert SCRATCH_DSN
    conn = await asyncpg.connect(SCRATCH_DSN)
    table = "procurement_package_wbs_nodes"
    try:
        async with conn.transaction():
            await conn.execute("CREATE ROLE procurement_links_rls_probe NOLOGIN NOBYPASSRLS")
            await conn.execute("GRANT USAGE ON SCHEMA public TO procurement_links_rls_probe")
            flags = await conn.fetchrow(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = $1::regclass", table
            )
            assert tuple(flags) == (True, True)
            await conn.execute(f"GRANT SELECT, UPDATE ON public.{table} TO procurement_links_rls_probe")
            await conn.execute("SET LOCAL ROLE procurement_links_rls_probe")
            for tenant, rows in (("", 0), (str(outsider), 0), (str(owner), expected)):
                await conn.execute("SELECT set_config('app.current_tenant', $1, true)", tenant)
                assert await conn.fetchval(f"SELECT count(*) FROM public.{table}") == rows
            await conn.execute("SELECT set_config('app.current_tenant', $1, true)", str(outsider))
            assert await conn.execute(f"UPDATE public.{table} SET position = position") == "UPDATE 0"
            await conn.execute("RESET ROLE")
            await conn.execute(f"REVOKE ALL ON public.{table} FROM procurement_links_rls_probe")
            await conn.execute("REVOKE USAGE ON SCHEMA public FROM procurement_links_rls_probe")
            await conn.execute("DROP ROLE procurement_links_rls_probe")
    finally:
        await conn.close()


async def test_extra_links_follow_the_current_approved_baseline() -> None:
    """An extra link is validated against the newest approved WBS, not the package's baseline."""
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "20261230_0001")
        async with session() as db:
            scope = await _scope(db)
            await db.commit()
            _, nodes, first = await _baseline_one(db, scope)
            params = {
                "id": uuid4(),
                "tenant": scope.tenant,
                "project": scope.project,
                "reference": "BUY-MULTI-03",
            }
            await db.execute(text(_INSERT_PACKAGE), {**params, "node": nodes["1.2"]})
            await db.commit()

            # A second approved baseline retires node 2; the primary link keeps applying.
            second_change_set = await _new(db, scope, "Baseline 2")
            await _cmd(db, scope, second_change_set, RemoveNode(node_id=nodes["2"]))
            await _submit(db, scope, second_change_set)
            second = await _approve(db, scope, second_change_set)
            assert second.baseline_no == first.baseline_no + 1

            # A node the newest baseline retired can no longer become an extra link.
            with pytest.raises(DBAPIError, match="PROCUREMENT_APPROVED_WBS_NODE_REQUIRED"):
                async with db.begin_nested():
                    await db.execute(
                        text(_INSERT_LINK),
                        {**params, "node": nodes["2"], "baseline": first.baseline_id, "position": 2},
                    )
            await db.rollback()

            # A node the newest baseline still approves links against that newest baseline.
            await db.execute(
                text(_INSERT_LINK),
                {**params, "node": nodes["1.1"], "baseline": first.baseline_id, "position": 2},
            )
            await db.commit()
            assert (await db.execute(text(_SET), params)).all() == [
                (nodes["1.2"], first.baseline_id, 1),
                (nodes["1.1"], second.baseline_id, 2),
            ]
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def test_the_backfill_reaches_packages_that_already_exist() -> None:
    """The mandatory link is backfilled as the owner, before FORCE RLS hides the new table."""
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "20261225_0001")
        params = {
            "id": uuid4(),
            "tenant": None,
            "project": None,
            "reference": "BUY-MULTI-04",
        }
        async with session() as db:
            scope = await _scope(db)
            await db.commit()
            _, nodes, first = await _baseline_one(db, scope)
            params |= {"tenant": scope.tenant, "project": scope.project}
            await db.execute(text(_INSERT_PACKAGE), {**params, "node": nodes["1.2"]})
            await db.commit()

        _alembic("upgrade", "20261230_0001")

        async with session() as db:
            assert (await db.execute(text(_SET), params)).all() == [
                (nodes["1.2"], first.baseline_id, 1),
            ]
    finally:
        await engine.dispose()
        await _drop_scratch_database()
