"""A5: las dos tablas nuevas aíslan de verdad entre tenants, no solo por texto.

La prueba monta la base migrada, dos tenants con su paquete, su etapa de recorrido
y su línea de presupuesto, y consulta con un rol sin privilegios (no superusuario,
no dueño de las tablas): el que decide entonces es RLS, no la cláusula WHERE que
escriba la aplicación.
"""

from uuid import UUID, uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.documents.adapters.storage.local_file_storage_service import LocalFileStorageService
from tests.integration.budget_forecast.test_budget_forecast_pg import upload_revision
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _maintenance_dsn,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope
from tests.modules.integration.test_pc2a2_wbs_governed_apply import _baseline_one

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]

PROBE = "c2pro_rls_probe"
TABLES = ("procurement_package_route_steps", "procurement_package_budget_lines")


async def _drop_probe_role() -> None:
    """El rol de la prueba es global y sobrevive a la base: si se queda, la siguiente no puede crearlo."""

    assert SCRATCH_DSN is not None
    admin = await asyncpg.connect(_maintenance_dsn(SCRATCH_DSN))
    try:
        await admin.execute(f"DROP ROLE IF EXISTS {PROBE}")
    finally:
        await admin.close()


async def _seed_budget(db, storage, owner, actor: UUID) -> None:
    """Una partida contratada para poder enlazarla desde el paquete."""

    revision = await upload_revision(
        db, storage, owner.tenant, owner.project, "presupuesto.xlsx", b"synthetic-budget"
    )
    for role in ("contracted", "cost_baseline"):
        await db.execute(text("""
            INSERT INTO budget_forecast_sources
                (tenant_id, project_id, role, document_id, revision_id, filename, source_format, selected_by)
            VALUES (:t, :p, :role, :d, :r, 'presupuesto.xlsx', 'xlsx', :actor)
        """), {"t": owner.tenant, "p": owner.project, "role": role,
               "d": revision.document_id, "r": revision.revision_id, "actor": actor})
        await db.execute(text("""
            INSERT INTO budget_forecast_lines
                (tenant_id, project_id, role, revision_id, item_code, amount, currency, locator)
            VALUES (:t, :p, :role, :r, '3.2', '1000.00', 'EUR', 'A1')
        """), {"t": owner.tenant, "p": owner.project, "role": role, "r": revision.revision_id})
    await db.commit()


async def _package_with_evidence(db, owner, nodes, actor: UUID) -> UUID:
    """Un paquete con una etapa de recorrido y una línea de presupuesto enlazada."""

    baseline = (await db.execute(text("""
        SELECT id FROM wbs_baselines WHERE tenant_id=:t AND project_id=:p LIMIT 1
    """), {"t": owner.tenant, "p": owner.project})).scalar()
    package = uuid4()
    await db.execute(text("""
        INSERT INTO procurement_packages
            (id, tenant_id, project_id, reference, name, wbs_node_id, linked_baseline_id, link_revision)
        VALUES (:id, :t, :p, 'BUY-01', 'Piping', :node, :baseline, 1)
    """), {"id": package, "t": owner.tenant, "p": owner.project,
           "node": next(iter(nodes.values())), "baseline": baseline})
    await db.execute(text("""
        INSERT INTO procurement_package_route_steps
            (id, tenant_id, project_id, package_id, stage, calendar_days, evidence_origin, evidence_ref, recorded_by)
        VALUES (:id, :t, :p, :pkg, 'fabrication', 5, 'user_confirmed', 'durations:1', :actor)
    """), {"id": uuid4(), "t": owner.tenant, "p": owner.project, "pkg": package, "actor": actor})
    await db.execute(text("""
        INSERT INTO procurement_package_budget_lines
            (id, tenant_id, project_id, package_id, role, item_code, created_by)
        VALUES (:id, :t, :p, :pkg, 'contracted', '3.2', :actor)
    """), {"id": uuid4(), "t": owner.tenant, "p": owner.project, "pkg": package, "actor": actor})
    await db.commit()
    return package


async def _probe_role(db) -> bool:
    """Un rol sin privilegios: con el superusuario, RLS no se aplica y la prueba no probaría nada."""

    await db.execute(text(f"DROP ROLE IF EXISTS {PROBE}"))
    await db.execute(text(f"CREATE ROLE {PROBE} NOLOGIN"))
    await db.execute(text(f"GRANT SELECT ON public.{TABLES[0]}, public.{TABLES[1]} TO {PROBE}"))
    await db.commit()
    return True


async def _visible_tenants(db, table: str, tenant: UUID) -> set[UUID]:
    """Lo que ve el rol sin privilegios con el contexto de un tenant, en una transacción."""

    await db.execute(text(f"SET LOCAL ROLE {PROBE}"))
    await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})
    rows = (await db.execute(text(f"SELECT DISTINCT tenant_id FROM public.{table}"))).scalars().all()
    return set(rows)


async def test_the_two_new_tables_isolate_tenants(tmp_path):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalFileStorageService(base_dir=tmp_path)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner, outsider = await _scope(db), await _scope(db)
            _, owner_nodes, _ = await _baseline_one(db, owner)
            _, outsider_nodes, _ = await _baseline_one(db, outsider)
            await _seed_budget(db, storage, owner, owner.author.user_id)
            await _seed_budget(db, storage, outsider, outsider.author.user_id)
            await _package_with_evidence(db, owner, owner_nodes, owner.author.user_id)
            await _package_with_evidence(db, outsider, outsider_nodes, outsider.author.user_id)
            await _probe_role(db)

        for table in TABLES:
            async with sessionmaker() as db:
                # Con el contexto del primero, solo el primero.
                assert await _visible_tenants(db, table, owner.tenant) == {owner.tenant}, table
                await db.rollback()
            async with sessionmaker() as db:
                # Y con el del segundo, solo el segundo: ni una fila del otro.
                assert await _visible_tenants(db, table, outsider.tenant) == {outsider.tenant}, table
                await db.rollback()
            async with sessionmaker() as db:
                # Sin contexto no se ve nada: falla cerrado.
                await db.execute(text(f"SET LOCAL ROLE {PROBE}"))
                rows = (await db.execute(text(f"SELECT DISTINCT tenant_id FROM public.{table}"))).scalars().all()
                assert set(rows) == set(), table
                await db.rollback()
    finally:
        await engine.dispose()
        # La base scratch y el rol se crean aquí: se borran aquí, o la segunda ejecución del
        # paso de PostgreSQL se encuentra el rol ya creado y la base con conexiones vivas.
        await _drop_scratch_database()
        await _drop_probe_role()
