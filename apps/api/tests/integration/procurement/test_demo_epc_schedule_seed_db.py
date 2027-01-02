"""El cronograma sintético de la demo, sembrado de verdad sobre PostgreSQL migrado.

El recorrido completo: se sube y se aprueba el cronograma con los servicios de producción, se
enlaza el nodo de cada paquete y después el sembrado de plazos escribe la fecha leyendo ese
vínculo. Si algo de la cadena falta, los dos sembrados se paran.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES, DemoSeedRefused, apply_plan
from scripts.seed_demo_epc_schedule import DemoSeedRefused as ScheduleSeedRefused
from scripts.seed_demo_epc_schedule import apply_schedule
from src.config import settings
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
    await db.flush()
    await db.execute(text(
        "INSERT INTO clauses (id, tenant_id, project_id, document_id, clause_code, full_text)"
        " VALUES (gen_random_uuid(), :tenant, :project, :contract, '7.2',"
        " 'El plazo de entrega de los suministros es el del cronograma aprobado.')"
    ), {"tenant": scope.tenant, "project": scope.project, "contract": contrato})
    await db.commit()
    return [nodos[codigo] for codigo in NODOS]


CLAUSULA = "7.2"
SEED_ROLE = "c2pro_demo_seed_probe"


async def _restricted_dsn(db) -> str:
    """Un rol sujeto a RLS: con el superusuario, las políticas no se aplican."""

    assert SCRATCH_DSN
    exists = await db.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": SEED_ROLE})
    if not exists:
        await db.execute(text(
            f"CREATE ROLE {SEED_ROLE} LOGIN PASSWORD 'probe' NOSUPERUSER NOBYPASSRLS"
        ))
    await db.execute(text(f"GRANT USAGE ON SCHEMA public TO {SEED_ROLE}"))
    await db.execute(text(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {SEED_ROLE}"
    ))
    await db.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {SEED_ROLE}"))
    await db.commit()
    url = make_url(SCRATCH_DSN).set(
        drivername="postgresql+asyncpg", username=SEED_ROLE, password="probe",
    )
    return url.render_as_string(hide_password=False)


async def _timings(db, scope):
    rows = await db.execute(text(
        "SELECT reference, required_on_site, need_activity_key, need_activity_locator,"
        "       need_activity_link_event_id"
        "  FROM procurement_packages WHERE tenant_id = :tenant AND project_id = :project"
    ), {"tenant": scope.tenant, "project": scope.project})
    return {row.reference: tuple(row)[1:] for row in rows}


async def test_the_demo_schedule_is_approved_and_feeds_the_package_deadlines(tmp_path, monkeypatch):
    assert SCRATCH_DSN
    monkeypatch.setattr(settings, "storage_provider", "local")
    monkeypatch.setattr(settings, "local_storage_path", str(tmp_path))
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    admin = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    admin_maker = async_sessionmaker(admin, expire_on_commit=False)
    restricted = None
    try:
        async with admin_maker() as db:
            scope = await _scope(db)
            nodos = await _project_world(db, scope)
            aprobador = await _user(db, scope.tenant, UserRole.ADMIN)
            await db.flush()
            # Las identidades las pone la prueba; el sembrado nunca las escribe.
            for user_id in (scope.author.user_id, aprobador.user_id):
                await db.execute(text("UPDATE users SET clerk_user_id = :clerk WHERE id = :user"),
                                 {"clerk": f"user_{user_id.hex}", "user": user_id})
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            # El sembrado recorre la ficha entera, también el paquete sin fecha (P-05).
            for item, nodo in zip(DEMO_PACKAGES, nodos, strict=True):
                await repo.create(uuid4(), {
                    "reference": item.reference, "name": f"Paquete {item.reference}",
                    "wbs_node_id": nodo, "incoterm_code": None, "incoterm_place": None,
                }, [])
            await db.commit()
            restricted = create_async_engine(await _restricted_dsn(db))
        maker = async_sessionmaker(restricted, expire_on_commit=False)

        async def sembrar(paso):
            # Como `get_session_with_tenant`: el tenant dura lo que dura la transacción.
            async with maker() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                                 {"tenant": str(scope.tenant)})
                result = await paso(db)
                await db.commit()
                return result

        def cronograma(db, clause_code=CLAUSULA):
            return apply_schedule(
                db, tenant=scope.tenant, project=scope.project, requested_by=scope.author.user_id,
                approved_by=aprobador.user_id, clause_code=clause_code,
            )

        def plazos(db):
            return apply_plan(
                db, tenant=scope.tenant, project=scope.project, confirmed_by=scope.author.user_id,
            )

        with pytest.raises(DemoSeedRefused, match="cronograma aprobado"):
            await sembrar(plazos)
        with pytest.raises(ScheduleSeedRefused, match="9.9"):
            await sembrar(lambda db: cronograma(db, "9.9"))

        primero = await sembrar(cronograma)
        await sembrar(plazos)
        async with admin_maker() as db:
            antes = await _timings(db, scope)
        for item in DEMO_PACKAGES:
            fecha, actividad, localizador, vinculo = antes[item.reference]
            assert (fecha, actividad) == (item.required_on_site, item.activity_key)
            if item.activity_key:
                assert localizador.startswith("Sheet!")
                assert str(vinculo) == primero["links"][item.activity_key]
            else:
                assert localizador is None and vinculo is None

        # Otro día, el mismo cronograma: la hora de generación no puede cambiar la huella.
        await asyncio.sleep(2.1)
        segundo = await sembrar(cronograma)
        assert segundo["already_approved"] is True
        assert segundo["blob_hash"] == primero["blob_hash"]
        await sembrar(plazos)
        async with admin_maker() as db:
            assert await _timings(db, scope) == antes
            assert await db.scalar(text(
                "SELECT count(*) FROM documents WHERE document_type = 'schedule'"
            )) == 1
    finally:
        if restricted is not None:
            await restricted.dispose()
        await admin.dispose()
