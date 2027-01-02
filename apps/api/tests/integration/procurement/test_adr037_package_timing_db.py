"""El plazo del paquete se guarda, se relee y no se pisa, sobre PostgreSQL migrado.

El esquema lo pone Alembic, no `create_all`: las tablas del plan de compras son SQL a mano.
La prueba ejerce la escritura real (versión incluida) y lee lo guardado por el mismo camino
que usa el plan.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from src.wbs.application.governed_change_service import AddNode, NodeSpec
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope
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

ON_SITE = date(2026, 11, 1)


def _values(package_id, link_event_id) -> dict:
    return {
        "required_on_site": ON_SITE,
        "need_activity_key": "ACT-100",
        "need_activity_locator": "Sheet!2",
        "need_activity_link_event_id": link_event_id,
        "order_origin": "user_confirmed",
        "order_ref": f"purchase-plan-timing:{package_id}",
    }


def _steps() -> list[dict]:
    return [
        {"id": uuid4(), "stage": "fabrication", "calendar_days": 45,
         "evidence_origin": "approved_source", "evidence_ref": "contrato.pdf:3", "predecessors": []},
        {"id": uuid4(), "stage": "transport", "calendar_days": 10,
         "evidence_origin": "user_confirmed", "evidence_ref": "correo del proveedor",
         "predecessors": ["fabrication"]},
        {"id": uuid4(), "stage": "inspection_or_fat", "calendar_days": 0,
         "evidence_origin": "user_confirmed", "evidence_ref": "No aplica", "predecessors": []},
        {"id": uuid4(), "stage": "customs", "calendar_days": 0,
         "evidence_origin": "user_confirmed", "evidence_ref": "No aplica", "predecessors": []},
    ]


async def test_the_saved_deadline_round_trips_and_a_stale_version_never_overwrites():
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    link_event_id = uuid4()
    try:
        async with sessionmaker() as db:
            scope = await _scope(db)
            _, nodes, _ = await _baseline_one(db, scope)
            node_id = next(iter(nodes.values()))
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            package_id = uuid4()
            await repo.create(package_id, {
                "reference": "RV-P01", "name": "Estructura metálica", "wbs_node_id": node_id,
                "incoterm_code": None, "incoterm_place": None,
            }, [])
            fresh = await repo.read_timing(package_id)
            assert fresh is not None
            # La fila nace sin plazo y en la versión 1, que es la que verá el primer editor.
            assert (fresh["timing_version"], fresh["required_on_site"]) == (1, None)

            assert await repo.save_timing(
                package_id, expected_version=1, values=_values(package_id, link_event_id),
                steps=_steps(), actor_id=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            saved = await repo.read_timing(package_id)
            assert saved is not None
            assert saved["timing_version"] == 2
            assert saved["required_on_site"] == ON_SITE
            assert saved["need_activity_key"] == "ACT-100"
            assert saved["need_activity_link_event_id"] == link_event_id
            assert saved["timing_confirmed_at"] is None
            assert {step["stage"]: step["calendar_days"] for step in saved["route_steps"]} == {
                "fabrication": 45, "transport": 10, "inspection_or_fat": 0, "customs": 0,
            }
            # El plan ve la fecha guardada y sigue sin límite: nadie la ha confirmado.
            snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
            # El snapshot llega del jsonb: los identificadores vuelven como texto.
            row = {str(item["id"]): item for item in snapshot["packages"]}[str(package_id)]
            assert str(row["required_on_site"]).startswith(ON_SITE.isoformat())
            assert row["timing_confirmed_at"] is None

            # La versión que leyó un segundo editor ya no es la de la base: no se escribe nada.
            assert not await repo.save_timing(
                package_id, expected_version=1,
                values={**_values(package_id, link_event_id), "required_on_site": date(2027, 1, 1)},
                steps=_steps(), actor_id=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            untouched = await repo.read_timing(package_id)
            assert untouched is not None
            assert (untouched["required_on_site"], untouched["timing_version"]) == (ON_SITE, 2)

            # Confirmar deja quién y cuándo, y sube la versión una vez más.
            assert await repo.save_timing(
                package_id, expected_version=2, values=_values(package_id, link_event_id),
                steps=_steps(), actor_id=scope.author.user_id,
                confirmed_at=datetime.now(UTC), confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            confirmed = await repo.read_timing(package_id)
            assert confirmed is not None
            assert confirmed["timing_version"] == 3
            assert confirmed["timing_confirmed_by"] == scope.author.user_id
            assert confirmed["timing_confirmed_at"] is not None
    finally:
        await engine.dispose()


PROBE_ROLE = "c2pro_timing_probe"
PROBE_PASSWORD = "probe-only-for-this-test"


async def _probe_role(db) -> str:
    """Un rol de conexión sin privilegios: con el superusuario, RLS no se aplica y no se prueba nada."""

    await db.execute(text(f"DROP ROLE IF EXISTS {PROBE_ROLE}"))
    await db.execute(text(f"CREATE ROLE {PROBE_ROLE} LOGIN PASSWORD '{PROBE_PASSWORD}'"))
    # Privilegios en todo el esquema: los disparadores del paquete consultan el WBS y los
    # conjuntos de cambio, y con permisos a mano siempre falta una tabla.
    await db.execute(text(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {PROBE_ROLE}"
    ))
    await db.commit()
    return SCRATCH_DSN.replace("postgresql://postgres:postgres@", f"postgresql://{PROBE_ROLE}:{PROBE_PASSWORD}@")


async def test_the_deadline_is_read_inside_the_transaction_because_rls_hides_it_after():
    """El tenant se fija con `SET LOCAL`: al cerrar la transacción, RLS esconde la fila escrita.

    Por eso las rutas leen antes del `commit`. Con el superusuario esto no se ve, así que la
    prueba se conecta con un rol sin privilegios.
    """

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    admin = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    admin_maker = async_sessionmaker(admin, expire_on_commit=False)
    probe = None
    link_event_id = uuid4()
    try:
        async with admin_maker() as db:
            scope = await _scope(db)
            _, nodes, _ = await _baseline_one(db, scope)
            node_id = next(iter(nodes.values()))
            probe_dsn = await _probe_role(db)
        probe = create_async_engine(probe_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        maker = async_sessionmaker(probe, expire_on_commit=False)

        async with maker() as db:
            await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                             {"t": str(scope.tenant)})
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            package_id = uuid4()
            await repo.create(package_id, {
                "reference": "RV-RLS", "name": "Estructura metálica", "wbs_node_id": node_id,
                "incoterm_code": None, "incoterm_place": None,
            }, [])
            assert await repo.save_timing(
                package_id, expected_version=1, values=_values(package_id, link_event_id),
                steps=_steps(), actor_id=scope.author.user_id,
            )
            # Dentro de la transacción, con el tenant puesto, la fila se lee.
            inside = await repo.read_timing(package_id)
            assert inside is not None and inside["required_on_site"] == ON_SITE
            await db.commit()
            # Cerrada la transacción, el `SET LOCAL` se fue: sin tenant, RLS no deja ver nada.
            assert await repo.read_timing(package_id) is None

        # Y lo guardado está: lo ve quien vuelve a abrir con el tenant puesto.
        async with maker() as db:
            await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                             {"t": str(scope.tenant)})
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            stored = await repo.read_timing(package_id)
            assert stored is not None
            assert (stored["required_on_site"], stored["timing_version"]) == (ON_SITE, 2)
    finally:
        if probe is not None:
            await probe.dispose()
        await admin.dispose()


async def test_the_confirmation_expires_when_a_newer_revision_of_the_schedule_is_approved(tmp_path):
    """La fecha confirmada vale mientras el vínculo apunte a la revisión aprobada vigente.

    Es el RED de G5 sobre #1622: con la regla vieja, confirmar con la revisión A y aprobar
    después la B del mismo cronograma (mismo nodo, misma línea base) dejaba la fecha vieja por
    buena para siempre. Ahora la confirmación caduca, y vuelve a contar al reenlazar.
    """

    from tests.integration.product_control.approved_schedule_fixture import approved_schedule

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as db:
            scope = await _scope(db)
            _, nodes, _ = await _baseline_one(db, scope)
            node_id = next(iter(nodes.values()))
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            package_id = uuid4()
            await repo.create(package_id, {
                "reference": "RV-CAD", "name": "Estructura metálica", "wbs_node_id": node_id,
                "incoterm_code": None, "incoterm_place": None,
            }, [])
            # La línea base del paquete es la vigente del proyecto: la misma que lee `_TIMING_ROW`.
            baseline_id = (await repo.read_timing(package_id))["baseline_id"]
            first = await approved_schedule(
                db, sessionmaker, tmp_path, tenant=scope.tenant, project=scope.project,
                actor=scope.author.user_id, node=node_id, baseline=baseline_id,
            )
            # Confirmada contra la revisión A del cronograma: el plan la da por buena.
            assert await repo.save_timing(
                package_id, expected_version=1, values=_values(package_id, first["link_event_id"]),
                steps=_steps(), actor_id=scope.author.user_id,
                confirmed_at=datetime.now(UTC), confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            current = await repo.read_timing(package_id)
            assert current is not None
            assert current["timing_confirmed_at"] is not None
            assert current["timing_confirmation_current"] is True

        # Se aprueba una revisión nueva del MISMO cronograma, con el mismo nodo y línea base.
        async with sessionmaker() as db:
            second = await approved_schedule(
                db, sessionmaker, tmp_path, tenant=scope.tenant, project=scope.project,
                actor=scope.author.user_id, node=node_id, baseline=baseline_id,
                document=first["document"], revision_of=first["revision"],
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            expired = await repo.read_timing(package_id)
            assert expired is not None
            # Sigue confirmada —nadie la ha retirado— pero ya no la respalda el cronograma
            # aprobado vigente, así que el plan deja de dar la fecha por buena.
            assert expired["timing_confirmed_at"] is not None
            assert expired["timing_confirmation_current"] is False
            snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
            row = {str(item["id"]): item for item in snapshot["packages"]}[str(package_id)]
            assert row.get("timing_confirmation_current") is False

        # Reenlazar con la revisión vigente y volver a confirmar la recupera.
        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            current_version = (await repo.read_timing(package_id))["timing_version"]
            assert await repo.save_timing(
                package_id, expected_version=current_version,
                values=_values(package_id, second["link_event_id"]), steps=_steps(),
                actor_id=scope.author.user_id,
                confirmed_at=datetime.now(UTC), confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            restored = await repo.read_timing(package_id)
            assert restored is not None
            assert restored["timing_confirmation_current"] is True

        # Un segundo cronograma aprobado en el proyecto: el servicio que confirma ya no
        # sabría cuál es la línea base, así que el plan tampoco da la fecha por buena.
        async with sessionmaker() as db:
            await approved_schedule(
                db, sessionmaker, tmp_path, tenant=scope.tenant, project=scope.project,
                actor=scope.author.user_id, node=node_id, baseline=baseline_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            ambiguous = await repo.read_timing(package_id)
            assert ambiguous is not None
            assert ambiguous["timing_confirmation_current"] is False
            # Dos líneas base aprobadas no rompen la lectura del plan: la fecha simplemente
            # deja de contar, que es lo que ya hace el servicio que confirma.
            snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
            row = {str(item["id"]): item for item in snapshot["packages"]}[str(package_id)]
            assert row.get("timing_confirmation_current") is False
    finally:
        await engine.dispose()


async def test_the_confirmation_expires_when_the_package_moves_node(tmp_path):
    """El vínculo es de un nodo: si el paquete se va a otro, la fecha vieja no cuenta."""

    from tests.integration.product_control.approved_schedule_fixture import approved_schedule

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as db:
            scope = await _scope(db)
            _, nodes, _ = await _baseline_one(db, scope)
            node_id = nodes["2"]
            otro = nodes["1.1"]
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            package_id = uuid4()
            await repo.create(package_id, {
                "reference": "RV-NODO", "name": "Estructura metálica", "wbs_node_id": node_id,
                "incoterm_code": None, "incoterm_place": None,
            }, [])
            baseline_id = (await repo.read_timing(package_id))["baseline_id"]
            approved = await approved_schedule(
                db, sessionmaker, tmp_path, tenant=scope.tenant, project=scope.project,
                actor=scope.author.user_id, node=node_id, baseline=baseline_id,
            )
            assert await repo.save_timing(
                package_id, expected_version=1, values=_values(package_id, approved["link_event_id"]),
                steps=_steps(), actor_id=scope.author.user_id,
                confirmed_at=datetime.now(UTC), confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            vigente = await repo.read_timing(package_id)
            assert vigente is not None and vigente["timing_confirmation_current"] is True

        # El paquete se va a otro nodo de la misma WBS: el vínculo ya no es el suyo.
        async with sessionmaker() as db:
            await db.execute(text(
                "UPDATE procurement_packages SET wbs_node_id = :nodo"
                " WHERE tenant_id = :tenant AND project_id = :project AND id = :package"
            ), {"nodo": otro, "tenant": scope.tenant, "project": scope.project, "package": package_id})
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            moved = await repo.read_timing(package_id)
            assert moved is not None
            assert moved["timing_confirmed_at"] is not None
            assert moved["timing_confirmation_current"] is False
            snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
            row = {str(item["id"]): item for item in snapshot["packages"]}[str(package_id)]
            assert row.get("timing_confirmation_current") is False

        # Y vuelve: el vínculo sigue siendo el del nodo de antes.
        async with sessionmaker() as db:
            await db.execute(text(
                "UPDATE procurement_packages SET wbs_node_id = :nodo"
                " WHERE tenant_id = :tenant AND project_id = :project AND id = :package"
            ), {"nodo": node_id, "tenant": scope.tenant, "project": scope.project, "package": package_id})
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            back = await repo.read_timing(package_id)
            assert back is not None and back["timing_confirmation_current"] is True

            # Mismo contenido y mismo cronograma, pero otro tipo de evento: no es un vínculo
            # aprobado del cronograma y no puede sostener la fecha.
            parecido = uuid4()
            await db.execute(text(
                "INSERT INTO project_events SELECT (jsonb_populate_record(e, jsonb_build_object("
                " 'event_id', CAST(:parecido AS text), 'event_type', 'budget.wbs_link_approved',"
                " 'idempotency_key', CAST(:parecido AS text)))).* FROM project_events e"
                " WHERE e.event_id = :vinculo"
            ), {"parecido": str(parecido), "vinculo": approved["link_event_id"]})
            await db.execute(text(
                "UPDATE procurement_packages SET need_activity_link_event_id = :parecido"
                " WHERE tenant_id = :tenant AND project_id = :project AND id = :package"
            ), {"parecido": parecido, "tenant": scope.tenant, "project": scope.project, "package": package_id})
            impostor = await repo.read_timing(package_id)
            assert impostor is not None and impostor["timing_confirmation_current"] is False
    finally:
        await engine.dispose()


async def test_the_confirmation_expires_when_the_wbs_is_approved_again(tmp_path):
    """La línea base también cuenta: una WBS nueva aprobada invalida el vínculo de la anterior."""

    from tests.integration.product_control.approved_schedule_fixture import approved_schedule

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    _alembic("upgrade", "head")
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as db:
            scope = await _scope(db)
            _, nodes, _ = await _baseline_one(db, scope)
            node_id = nodes["2"]
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            package_id = uuid4()
            await repo.create(package_id, {
                "reference": "RV-WBS", "name": "Estructura metálica", "wbs_node_id": node_id,
                "incoterm_code": None, "incoterm_place": None,
            }, [])
            baseline_id = (await repo.read_timing(package_id))["baseline_id"]
            approved = await approved_schedule(
                db, sessionmaker, tmp_path, tenant=scope.tenant, project=scope.project,
                actor=scope.author.user_id, node=node_id, baseline=baseline_id,
            )
            assert await repo.save_timing(
                package_id, expected_version=1, values=_values(package_id, approved["link_event_id"]),
                steps=_steps(), actor_id=scope.author.user_id,
                confirmed_at=datetime.now(UTC), confirmed_by=scope.author.user_id,
            )
            await db.commit()

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            vigente = await repo.read_timing(package_id)
            assert vigente is not None and vigente["timing_confirmation_current"] is True

        # Se aprueba una WBS nueva del proyecto: el vínculo era de la línea base anterior. El nodo
        # del paquete sigue en ella, así que lo único que cambia es la línea base.
        async with sessionmaker() as db:
            change_set_id = await _new(db, scope, "Baseline 2")
            await _cmd(db, scope, change_set_id, AddNode(NodeSpec("Mechanical", "3")))
            await _submit(db, scope, change_set_id)
            await _approve(db, scope, change_set_id)

        async with sessionmaker() as db:
            repo = PackagePlanRepository(db, scope.tenant, scope.project)
            stale = await repo.read_timing(package_id)
            assert stale is not None
            assert stale["baseline_id"] != baseline_id
            assert stale["wbs_node_id"] == node_id
            assert stale["timing_confirmed_at"] is not None
            assert stale["timing_confirmation_current"] is False
            snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
            row = {str(item["id"]): item for item in snapshot["packages"]}[str(package_id)]
            assert row.get("timing_confirmation_current") is False
    finally:
        await engine.dispose()
