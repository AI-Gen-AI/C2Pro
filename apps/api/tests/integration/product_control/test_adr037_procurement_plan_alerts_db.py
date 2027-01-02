"""C4 alerts in the purchase plan read, on migrated PostgreSQL.

The plan calculates its milestone alerts when it is read, from what the project has stored:
the confirmed limit, the approved lead time and the purchase state. Nothing is written by
reading, and a datum that is missing is reported as missing instead of assumed.
"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.core.auth.models import UserRole
from src.procurement.adapters.http import package_plan_router as plan
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import (
    _scope,
    _user,
)
from tests.modules.integration.test_pc2a2_wbs_governed_apply import _baseline_one

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]


async def test_plan_read_projects_c4_alerts_from_stored_evidence(monkeypatch):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    today = datetime.now(UTC).date()
    try:
        _alembic("upgrade", "head")
        async with sessions() as db:
            owner = await _scope(db)
            editor = await _user(db, owner.tenant, UserRole.USER)
            _, nodes, _baseline = await _baseline_one(db, owner)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessions() as db:
                await db.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(tenant_id)},
                )
                try:
                    yield db
                except Exception:
                    await db.rollback()
                    raise

        async def actor():
            return plan.User(id=editor.user_id, tenant_id=owner.tenant, role=UserRole.USER, is_active=True)

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan"
            created = {}
            for reference, node in (("PKG-TIGHT", nodes["2"]), ("PKG-LATE", nodes["1.1"]), ("PKG-OPEN", nodes["1"])):
                response = await http.post(path + "/packages", json={
                    "reference": reference, "name": f"Paquete {reference}", "wbs_node_id": str(node),
                })
                assert response.status_code == 201, response.text
                created[reference] = response.json()["id"]

            async with sessions() as db:
                await db.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(owner.tenant)},
                )
                # PKG-TIGHT: 40 días de cadena más los 15 del ciclo de compra del proyecto (el
                # valor por defecto de la migración 20261230_0004), con fecha en obra confirmada:
                # el límite queda en 5 días. PKG-LATE: la misma evidencia con la obra ya pasada.
                for reference, on_site in (("PKG-TIGHT", today + timedelta(days=60)),
                                           ("PKG-LATE", today - timedelta(days=5))):
                    package = created[reference]
                    # La confirmación se apoya en un vínculo aprobado del nodo y la línea base
                    # del paquete: sin él, el plan ya no da la fecha por buena.
                    link_event = uuid4()
                    await db.execute(text("""
                        INSERT INTO project_events (event_id, project_id, tenant_id, event_type,
                                                    payload, evidence_refs, occurred_at)
                        SELECT :event, p.project_id, p.tenant_id, 'schedule.link.approved',
                               jsonb_build_object(
                                   'wbs_node_id', p.wbs_node_id::text,
                                   'wbs_baseline_id', (SELECT b.id::text FROM wbs_baselines b
                                                        WHERE b.tenant_id = p.tenant_id
                                                          AND b.project_id = p.project_id
                                                        ORDER BY b.baseline_no DESC LIMIT 1)),
                               '[]'::jsonb, now()
                        FROM procurement_packages p
                        WHERE p.tenant_id = :tenant AND p.project_id = :project AND p.id = :package
                    """), {"event": link_event, "tenant": owner.tenant, "project": owner.project,
                           "package": package})
                    await db.execute(text("""
                        UPDATE procurement_packages
                        SET required_on_site = :on_site, timing_confirmed_at = :confirmed_at,
                            timing_confirmed_by = :confirmed_by,
                            route_order_evidence_origin = 'user_confirmed',
                            route_order_evidence_ref = 'dossier sintético',
                            need_activity_link_event_id = :link
                        WHERE tenant_id = :tenant AND project_id = :project AND id = :package
                    """), {"on_site": on_site, "confirmed_at": datetime.now(UTC),
                           "confirmed_by": editor.user_id, "tenant": owner.tenant,
                           "project": owner.project, "package": package, "link": link_event})
                    # El recorrido va completo y con su orden guardado: sin él el plan no calcula
                    # plazo (no suma etapas en serie a ciegas). Las tres etapas que no aplican van
                    # a 0 días, así que la cadena sigue siendo de 40.
                    cadena = (
                        ("fabrication", 40, []),
                        ("inspection_or_fat", 0, ["fabrication"]),
                        ("transport", 0, ["inspection_or_fat"]),
                        ("customs", 0, ["transport"]),
                    )
                    for stage, days, predecessors in cadena:
                        await db.execute(text("""
                            INSERT INTO procurement_package_route_steps
                                (id, tenant_id, project_id, package_id, stage, calendar_days,
                                 evidence_origin, evidence_ref, predecessors, recorded_by)
                            VALUES (:id, :tenant, :project, :package, :stage, :days,
                                    'user_confirmed', 'dossier sintético', :predecessors, :recorded_by)
                        """), {"id": uuid4(), "tenant": owner.tenant, "project": owner.project,
                               "package": package, "stage": stage, "days": days,
                               "predecessors": predecessors, "recorded_by": editor.user_id})
                    # En ofertas no es una compra: el paquete sigue sin comprar.
                    await db.execute(text("""
                        INSERT INTO procurement_package_status_history
                            (id, tenant_id, project_id, package_id, status, effective_on, actor_id)
                        VALUES (:id, :tenant, :project, :package, 'in_offers', :effective_on, :actor)
                    """), {"id": uuid4(), "tenant": owner.tenant, "project": owner.project,
                           "package": package, "effective_on": today, "actor": editor.user_id})
                await db.commit()

            projected = (await http.get(path)).json()
            alerts = {alert["package_reference"]: alert for alert in projected["milestone_alerts"]}

            # El hito que el plan acredita, con su límite y su banda.
            tight = alerts["PKG-TIGHT"]
            assert tight["package_id"] == created["PKG-TIGHT"]
            assert tight["title"] == "Comprar antes de"
            assert tight["kind"] == "purchase_limit"
            assert tight["due_date"] == (today + timedelta(days=5)).isoformat()
            assert (tight["severity"], tight["band"]) == ("high", "fair")
            assert tight["missing_reason"] is None
            # El límite ya pasó y el paquete no consta comprado.
            assert (alerts["PKG-LATE"]["severity"], alerts["PKG-LATE"]["band"]) == ("critical", "late")
            # Sin fecha confirmada no se inventa un límite: se dice qué falta.
            opened = alerts["PKG-OPEN"]
            assert opened["due_date"] is None
            assert (opened["severity"], opened["band"]) == ("medium", "no_evidence")
            assert opened["missing_reason"] == "sin fecha límite confirmada del paquete"
            # Orden del panel: la crítica primero.
            assert [alert["package_reference"] for alert in projected["milestone_alerts"]][0] == "PKG-LATE"

            # Pedido emitido acreditado: la alerta de ese paquete desaparece al releer.
            async with sessions() as db:
                await db.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(owner.tenant)},
                )
                await db.execute(text("""
                    INSERT INTO procurement_package_status_history
                        (id, tenant_id, project_id, package_id, status, effective_on, actor_id)
                    VALUES (:id, :tenant, :project, :package, 'order_issued', :effective_on, :actor)
                """), {"id": uuid4(), "tenant": owner.tenant, "project": owner.project,
                       "package": created["PKG-TIGHT"], "effective_on": today, "actor": editor.user_id})
                await db.commit()

            reread = (await http.get(path)).json()
            assert "PKG-TIGHT" not in {alert["package_reference"] for alert in reread["milestone_alerts"]}
            assert {alert["package_reference"] for alert in reread["milestone_alerts"]} == {"PKG-LATE", "PKG-OPEN"}
            # Leer el plan no escribe nada: los mismos paquetes, en el mismo conjunto.
            assert {item["id"] for item in reread["packages"]} == set(created.values())
    finally:
        await engine.dispose()
        await _drop_scratch_database()
