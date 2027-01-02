"""El cronograma sintético de la demo, sembrado de verdad sobre PostgreSQL migrado.

El recorrido completo: se sube y se aprueba el cronograma con los servicios de producción, se
enlaza el nodo de cada paquete y después el sembrado de plazos escribe la fecha leyendo ese
vínculo. Si algo de la cadena falta, los dos sembrados se paran.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from tests.integration.procurement.test_adr037_package_timing_db import _probe_role

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES, DemoSeedRefused, apply_plan
from scripts.seed_demo_epc_schedule import apply_schedule
from src.core.auth.models import UserRole
from src.documents.adapters.persistence.models import DocumentORM
from src.documents.domain.models import DocumentType
from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from src.wbs.application.governed_change_service import AddNode, NodeSpec
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope, _user
from tests.modules.integration.test_pc2a2_wbs_governed_apply import (
    _approve,
    _cmd,
    _new,
    _submit,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]

# Un nodo por paquete con actividad: cada vínculo es de un nodo y de una fila.
NODOS = ("1", "1.1", "1.2", "2", "3", "4")


async def _project_world(db, scope):
    """Cinco nodos en la WBS aprobada y un contrato: lo que el sembrado exige encontrar."""

    change_set_id = await _new(db, scope, "Demo EPC")
    ids = await _cmd(db, scope, change_set_id, AddNode(NodeSpec("Civil", "1", "control_account", "core:discipline")))
    raiz = ids.node_ids[0]
    for codigo, nombre in (("1.1", "Earthworks"), ("1.2", "Foundations")):
        await _cmd(db, scope, change_set_id, AddNode(NodeSpec(nombre, codigo, "work_package"), parent_id=raiz))
    for codigo, nombre in (("2", "Electrical"), ("3", "Mechanical"), ("4", "Plumbing")):
        await _cmd(db, scope, change_set_id, AddNode(NodeSpec(nombre, codigo)))
    await _submit(db, scope, change_set_id)
    await _approve(db, scope, change_set_id)
    nodos = {
        row.code: row.id
        for row in (
            await db.execute(text(
                "SELECT code, id FROM wbs_nodes WHERE tenant_id = :tenant AND project_id = :project"
            ), {"tenant": scope.tenant, "project": scope.project})
        )
    }
    contrato = uuid4()
    db.add(DocumentORM(
        id=contrato, tenant_id=scope.tenant, project_id=scope.project,
        document_type=DocumentType.CONTRACT, filename="contrato-demo.pdf", file_format=".pdf",
        file_hash="b" * 64, created_by=scope.author.user_id,
    ))
    await db.commit()
    return [nodos[codigo] for codigo in NODOS]


async def test_the_demo_schedule_is_approved_and_feeds_the_package_deadlines(tmp_path):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as db:
            scope = await _scope(db)
            nodos = await _project_world(db, scope)
            aprobador = await _user(db, scope.tenant, UserRole.ADMIN)
            con_fecha = [item for item in DEMO_PACKAGES if item.activity_key and item.required_on_site]
            # El sembrado recorre la ficha entera, también los paquetes sin fecha (P-05).
            assert len(DEMO_PACKAGES) == len(nodos)
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            for item, nodo in zip(DEMO_PACKAGES, nodos, strict=True):
                await repo.create(uuid4(), {
                    "reference": item.reference, "name": f"Paquete {item.reference}",
                    "wbs_node_id": nodo, "incoterm_code": None, "incoterm_place": None,
                }, [])
            await db.commit()

        # Sin cronograma aprobado, el sembrado de plazos se niega: no se inventa el vínculo.
        async with sessionmaker() as db:
            with pytest.raises(DemoSeedRefused):
                await apply_plan(
                    db, tenant=scope.tenant, project=scope.project, confirmed_by=scope.author.user_id,
                )
            await db.rollback()

        # El cronograma: subido, aprobado y enlazado por los servicios de producción.
        async with sessionmaker() as db:
            cronograma = await apply_schedule(
                db, tenant=scope.tenant, project=scope.project,
                requested_by=scope.author.user_id, approved_by=aprobador.user_id,
            )
            await db.commit()
        assert set(cronograma["links"]) == {item.activity_key for item in con_fecha}

        # Y el sembrado de plazos escribe la fecha leyendo ese vínculo.
        async with sessionmaker() as db:
            await apply_plan(
                db, tenant=scope.tenant, project=scope.project, confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            for item in con_fecha:
                paquete = await db.scalar(text(
                    "SELECT id FROM procurement_packages WHERE tenant_id = :tenant"
                    " AND project_id = :project AND reference = :reference"
                ), {"tenant": scope.tenant, "project": scope.project, "reference": item.reference})
                plazo = await repo.read_timing(paquete)
                assert plazo is not None
                assert plazo["required_on_site"] == item.required_on_site
                assert plazo["need_activity_key"] == item.activity_key
                assert plazo["need_activity_locator"].startswith("Sheet!")
                # La fecha cuenta porque el vínculo apunta al cronograma aprobado vigente.
                assert plazo["timing_confirmation_current"] is True
        # Repetir el sembrado del cronograma no escribe nada: ya está aprobado el mismo.
        async with sessionmaker() as db:
            repetido = await apply_schedule(
                db, tenant=scope.tenant, project=scope.project,
                requested_by=scope.author.user_id, approved_by=aprobador.user_id,
            )
        assert repetido.get("already_approved") is True
        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            for item in con_fecha:
                paquete = await db.scalar(text(
                    "SELECT id FROM procurement_packages WHERE tenant_id = :tenant"
                    " AND project_id = :project AND reference = :reference"
                ), {"tenant": scope.tenant, "project": scope.project, "reference": item.reference})
                plazo = await repo.read_timing(paquete)
                assert plazo is not None
                assert plazo["required_on_site"] == item.required_on_site
                assert plazo["timing_confirmation_current"] is True

        # Y con un rol sujeto a RLS: todo va en una transacción, así que el `SET LOCAL` no se
        # pierde y el contrato se ve. Con la versión que hacía varios `commit()`, aquí decía
        # «el proyecto no tiene contrato».
        probe_dsn = await _probe_role_from(sessionmaker)
        probe = create_async_engine(probe_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        probe_maker = async_sessionmaker(probe, expire_on_commit=False)
        try:
            async with probe_maker() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                 {"t": str(scope.tenant)})
                rls = await apply_schedule(
                    db, tenant=scope.tenant, project=scope.project,
                    requested_by=scope.author.user_id, approved_by=aprobador.user_id,
                )
                assert rls.get("already_approved") is True
        finally:
            await probe.dispose()
    finally:
        await engine.dispose()


async def _probe_role_from(sessionmaker) -> str:
    async with sessionmaker() as db:
        return await _probe_role(db)
