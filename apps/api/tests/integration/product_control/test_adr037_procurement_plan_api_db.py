"""Persisted plan HTTP projection and project/tenant boundaries on migrated PostgreSQL."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.core.auth.models import UserRole
from src.documents.adapters.storage.local_file_storage_service import LocalFileStorageService
from src.procurement.adapters.http import package_plan_router as plan
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _recreate_scratch_database,
)
from tests.integration.product_control.test_adr037_package_costs_api_db import (
    CONTRACTED,
    _link_contracted_part,
    _seed_budget,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _project, _scope, _user
from tests.modules.integration.test_pc2a2_wbs_governed_apply import _baseline_one

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]


async def test_procurement_plan_api_exposes_only_operational_scoped_packages(monkeypatch):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner, outsider = await _scope(db), await _scope(db)
            empty = await _project(db, owner.tenant)
            viewer = await _user(db, owner.tenant, UserRole.VIEWER)
            _, nodes, baseline = await _baseline_one(db, owner)
            _, outsider_nodes, _ = await _baseline_one(db, outsider)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessionmaker() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant_id)})
                try:
                    yield db
                except Exception:
                    await db.rollback()
                    raise

        async def actor():
            return plan.User(id=viewer.user_id if read_only else owner.author.user_id, tenant_id=owner.tenant,
                             role=UserRole.VIEWER if read_only else UserRole.USER, is_active=True)

        read_only = False
        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan"
            foreign_url = f"/projects/{outsider.project}/procurement-plan"
            empty_url = f"/projects/{empty}/procurement-plan"
            assert (await http.get(path)).json()["packages"] == []
            empty_plan = (await http.get(empty_url)).json()
            assert empty_plan["packages"] == empty_plan["coverage"] == empty_plan["deadlines"] == []
            assert (await http.get(foreign_url)).status_code == 404
            payload = {
                "reference": " BUY-01 ", "name": "Piping", "wbs_node_id": str(nodes["2"]),
                "incoterm": {"code": "FCA", "place": "Puerto de Cartagena"},
                "components": [
                    {"reference": "B", "name": "Installation", "strategy": "subcontract_installation_only"},
                    {"reference": "A", "name": "Supply", "strategy": "own_supply"},
                    {"reference": "C", "name": "Supply and configure", "strategy": "subcontract_with_supply"},
                ],
            }
            assert (await http.post(path + "/packages", json={**payload, "wbs_node_id": str(outsider_nodes["2"])})).status_code == 422
            assert (await http.post(foreign_url + "/packages", json=payload)).status_code == 404
            assert (await http.post(path + "/packages", json={**payload, "incoterm": {"code": "FCA"}})).status_code == 422
            assert (await http.post(path + "/packages", json={**payload, "components": [payload["components"][0]] * 2})).status_code == 409
            assert (await http.get(path)).json()["packages"] == []  # failed compound write rolled back all rows
            response = await http.post(path + "/packages", json=payload)
            assert response.status_code == 201, response.text
            saved = response.json()
            assert saved["reference"] == "BUY-01"
            assert saved["incoterm"] == payload["incoterm"]
            assert saved["wbs"] == {
                "node_id": str(nodes["2"]), "name": "Electrical", "code": "2",
                "baseline_id": str(baseline.baseline_id), "baseline_no": 1,
            }
            assert [(c["reference"], c["strategy"]) for c in saved["components"]] == [
                ("A", "own_supply"), ("B", "subcontract_installation_only"), ("C", "subcontract_with_supply"),
            ]
            projected = (await http.get(path)).json()
            assert projected["packages"] == [saved]
            assert projected["deadlines"] == [{
                "package_id": saved["id"], "buy_by": None, "is_estimate": False,
                "days_remaining": None, "band": None,
                "purchased": False, "missing_reason": "timing_not_confirmed",
            }]
            coverage = {node["code"]: node for node in projected["coverage"]}
            assert coverage["2"]["package_ids"] == [saved["id"]]
            assert coverage["2"]["state"] is None  # no status is not an unstarted status
            assert coverage["1"]["state"] == "no_purchases"
            assert (await http.post(path + "/packages", json=payload)).status_code == 409
            link_url = f"{path}/packages/{saved['id']}/wbs-link"
            reassign = {"expected_node_id": str(nodes["2"]), "new_node_id": str(nodes["1.1"]),
                        "expected_baseline_id": str(baseline.baseline_id)}
            read_only = True
            assert (await http.get(path)).status_code == 200
            assert (await http.post(path + "/packages", json=payload)).status_code == 403
            assert (await http.put(link_url, json=reassign)).status_code == 403
            read_only = False
            assert (await http.put(link_url, json={**reassign, "expected_baseline_id": str(uuid4())})).status_code == 409
            assert (await http.put(link_url, json={**reassign, "new_node_id": str(outsider_nodes["2"])})).status_code == 422
            assert (await http.put(f"{path}/packages/{uuid4()}/wbs-link", json=reassign)).status_code == 404
            result = await http.put(link_url, json=reassign)
            assert result.status_code == 200, result.text
            assert result.json()["wbs"]["node_id"] == reassign["new_node_id"]
            assert [v["node_id"] for v in result.json()["wbs_history"]] == [reassign["expected_node_id"], reassign["new_node_id"]]
            assert (await http.put(link_url, json=reassign)).status_code == 409
            status_url = f"{path}/packages/{saved['id']}/status-events"
            today = datetime.now(UTC).date()
            # El router fecha con el día del proyecto (Europe/Madrid), no con el de Greenwich:
            # entre las 23:00 y las 00:00 UTC Madrid ya va un día por delante, y una fecha
            # «de mañana» en UTC es hoy mismo para el proyecto.
            project_today = plan._project_today()
            update = {"status": "in_transit", "effective_on": project_today.isoformat()}
            assert saved["current_status"] is None and saved["status_history"] == []
            assert (await http.post(status_url, json={**update, "actor_id": str(uuid4())})).status_code == 422
            tomorrow = (project_today + timedelta(days=1)).isoformat()
            assert (await http.post(status_url, json={**update, "effective_on": tomorrow})).status_code == 422
            assert (await http.post(status_url, json={**update, "status": "unknown"})).status_code == 422
            read_only = True
            assert (await http.post(status_url, json=update)).status_code == 403
            read_only = False
            assert (await http.post(f"{foreign_url}/packages/{saved['id']}/status-events", json=update)).status_code == 404
            assert (await http.post(f"{empty_url}/packages/{saved['id']}/status-events", json=update)).status_code == 404
            result = await http.post(status_url, json=update)
            assert result.status_code == 201, result.text
            first = result.json()
            assert first["actor_id"] == str(owner.author.user_id)
            assert datetime.fromisoformat(first["recorded_at"]).astimezone(UTC).date() == today
            result = await http.post(status_url, json={"status": "awarded",
                "effective_on": (project_today - timedelta(days=1)).isoformat()})
            assert result.status_code == 201, result.text
            projected = (await http.get(path)).json()
            current = projected["packages"][0]
            # Transit without a documented issuance is not enough to claim the package was purchased.
            assert projected["deadlines"][0]["purchased"] is False
            assert next(n for n in projected["coverage"] if n["code"] == "1.1")["package_ids"] == [saved["id"]]
            assert current["current_status"] == first
            assert [v["status"] for v in current["status_history"]] == ["in_transit", "awarded"]
        await _component_rls_probe(owner.tenant, outsider.tenant)
        await _status_ledger_probe(owner.tenant, outsider.tenant, owner.author.user_id, saved["id"])

    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def _component_rls_probe(owner, outsider):
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("CREATE ROLE procurement_component_probe NOLOGIN NOBYPASSRLS")
            await conn.execute("GRANT USAGE ON SCHEMA public TO procurement_component_probe")
            await conn.execute("GRANT SELECT, INSERT ON procurement_package_components TO procurement_component_probe")
            assert tuple(await conn.fetchrow("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                                             "WHERE oid='public.procurement_package_components'::regclass")) == (True, True)
            await conn.execute("SET LOCAL ROLE procurement_component_probe")
            for tenant, count in ((str(owner), 3), (str(outsider), 0), ("", 0)):
                await conn.execute("SELECT set_config('app.current_tenant',$1,true)", tenant)
                assert await conn.fetchval("SELECT count(*) FROM procurement_package_components") == count
            with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
                await conn.execute("INSERT INTO procurement_package_components VALUES ($1,$2,$3,$4,'X','X','own_supply')",
                                   uuid4(), owner, uuid4(), uuid4())
        finally:
            await tx.rollback()
    finally:
        await conn.close()


async def _status_ledger_probe(owner, outsider, actor, package):
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            rel = "procurement_package_status_history"
            assert tuple(await conn.fetchrow("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                                             "WHERE oid='public.procurement_package_status_history'::regclass")) == (True, True)
            for command in (f"UPDATE {rel} SET status='awarded'", f"DELETE FROM {rel}"):
                with pytest.raises(asyncpg.RestrictViolationError, match="append-only"):
                    async with conn.transaction():
                        await conn.execute(command)
            await conn.execute("CREATE ROLE procurement_status_probe NOLOGIN NOBYPASSRLS")
            await conn.execute("GRANT USAGE ON SCHEMA public TO procurement_status_probe")
            await conn.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {rel} TO procurement_status_probe")
            await conn.execute("GRANT SELECT ON public.users TO procurement_status_probe")
            await conn.execute("SET LOCAL ROLE procurement_status_probe")
            for tenant, count in ((str(owner), 2), (str(outsider), 0), ("", 0)):
                await conn.execute("SELECT set_config('app.current_tenant',$1,true)", tenant)
                assert await conn.fetchval(f"SELECT count(*) FROM {rel}") == count
            await conn.execute("SELECT set_config('app.current_tenant',$1,true)", str(owner))
            assert await conn.execute(f"UPDATE {rel} SET status='awarded'") == "UPDATE 0"
            assert await conn.execute(f"DELETE FROM {rel}") == "DELETE 0"
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                async with conn.transaction():
                    await conn.execute(f"INSERT INTO {rel} (id,tenant_id,project_id,package_id,status,effective_on,actor_id) "
                                       "VALUES ($1,$2,$3,$4,'awarded',(now() AT TIME ZONE 'UTC')::date,$5)",
                                       uuid4(), owner, uuid4(), package, actor)
            await conn.execute("RESET ROLE")
            assert await conn.execute("DELETE FROM procurement_packages WHERE id=$1", package) == "DELETE 1"
            assert await conn.fetchval(f"SELECT count(*) FROM {rel}") == 0  # governed cleanup cascade only
        finally:
            await tx.rollback()
    finally:
        await conn.close()


async def test_need_date_preview_requires_exact_link_on_existing_package(monkeypatch, tmp_path):
    from tests.modules.integration.test_adr037_approved_need_date_pg import _schedule_world

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "head")
        async with sessions() as db:
            owner, _, _, _, _, _, reader, link = await _schedule_world(db, sessions, tmp_path)
            foreign, _, _, _, _, _, _, foreign_link = await _schedule_world(db, sessions, tmp_path)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessions() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant_id)})
                try:
                    yield db
                except Exception:
                    await db.rollback()
                    raise

        async def actor():
            return plan.User(id=owner["actor"], tenant_id=owner["tenant"], role=UserRole.USER, is_active=True)

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        app.dependency_overrides[plan.get_need_date_reader] = lambda: reader
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner['project']}/procurement-plan/packages"
            created = await http.post(path, json={
                "reference": "BUY-NEED-1", "name": "Synthetic package", "wbs_node_id": str(owner["node"]),
            })
            assert created.status_code == 201, created.text
            package = created.json()["id"]
            activities = await http.get(f"{path}/{package}/need-activities")
            assert activities.status_code == 200
            assert activities.headers["Cache-Control"] == "private, no-store"
            assert activities.json() == {"activities": [{
                "link_event_id": str(link.event_id), "activity_name": "Foundations",
                "activity": "ACT-100", "row_locator": "Sheet!2",
            }], "list_may_be_incomplete": False}
            url = f"{path}/{package}/need-date-preview"
            assert (await http.get(url)).status_code == 422
            preview = await http.get(url, params={"link_event_id": str(link.event_id)})
            assert preview.status_code == 200
            assert preview.headers["Cache-Control"] == "private, no-store"
            assert preview.json() == {"needed_on_site": "2026-11-01", "activity": "ACT-100",
                                      "row_locator": "Sheet!2", "missing_reason": None}
            for rejected in (foreign_link.event_id, uuid4()):
                result = await http.get(url, params={"link_event_id": str(rejected)})
                assert result.json() == {"needed_on_site": None, "activity": None, "row_locator": None,
                                         "missing_reason": "need_milestone_link_not_current_or_not_authorized"}
            assert (await http.get(
                f"/projects/{foreign['project']}/procurement-plan/packages/{package}/need-activities",
            )).status_code == 404
            assert (await http.get(f"{path}/{uuid4()}/need-activities")).status_code == 404
            assert (await http.get(path.removesuffix("/packages"))).json()["packages"] == [created.json()]
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def _commit_concurrent_amount_write(owner, package_id: UUID) -> None:
    """Confirma en otra conexión un cambio de referencia e importes, a mitad de la lectura."""

    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.current_tenant',$1,true)", str(owner.tenant))
            assert await conn.execute(
                "UPDATE procurement_packages SET reference=$2, amount=$3, amount_currency='EUR' "
                "WHERE id=$1 AND tenant_id=$4", package_id, "BUY-01-B", Decimal("200.00"), owner.tenant,
            ) == "UPDATE 1"
            assert await conn.execute(
                "UPDATE budget_forecast_lines SET amount=$4 WHERE tenant_id=$1 AND project_id=$2 "
                "AND role='contracted' AND item_code=$3", owner.tenant, owner.project, CONTRACTED,
                Decimal("1200.00"),
            ) == "UPDATE 1"
    finally:
        await conn.close()


async def test_plan_reads_packages_and_amounts_from_one_snapshot(monkeypatch, tmp_path):
    """Una escritura ya confirmada a mitad de la lectura no deja una vista mixta."""

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalFileStorageService(base_dir=tmp_path)
    try:
        _alembic("upgrade", "head")
        async with sessions() as db:
            owner = await _scope(db)
            _, nodes, _ = await _baseline_one(db, owner)
            await _seed_budget(db, storage, owner, owner.author.user_id)

        interleave: dict[str, object] = {"write": None, "fired": False}

        class _SessionWithInterleavedWrite:
            """Cuela una escritura confirmada justo después de la primera consulta del plan."""

            def __init__(self, session):
                self._session = session

            async def execute(self, statement, *args, **kwargs):
                result = await self._session.execute(statement, *args, **kwargs)
                write = interleave["write"]
                if write is not None and not interleave["fired"] and "procurement_packages" in str(statement):
                    interleave["fired"] = True
                    await write()
                return result

            def __getattr__(self, name):
                return getattr(self._session, name)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessions() as db:
                await db.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant_id)}
                )
                try:
                    yield _SessionWithInterleavedWrite(db)
                except Exception:
                    await db.rollback()
                    raise

        async def actor():
            return plan.User(id=owner.author.user_id, tenant_id=owner.tenant, role=UserRole.USER, is_active=True)

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan"
            created = await http.post(path + "/packages", json={
                "reference": "BUY-01", "name": "Piping", "wbs_node_id": str(nodes["2"]),
            })
            assert created.status_code == 201, created.text
            package = created.json()["id"]
            async with sessions() as db:
                await _link_contracted_part(db, owner, UUID(package), owner.author.user_id)
            bought = await http.put(f"{path}/packages/{package}/amount", json={"amount": "100.00", "currency": "EUR"})
            assert bought.status_code == 200, bought.text
            assert (bought.json()["purchased"], bought.json()["contracted"]) == ("100.00", "1000.00")

            interleave["write"] = lambda: _commit_concurrent_amount_write(owner, UUID(package))
            mixed = (await http.get(path)).json()
            assert interleave["fired"] is True
            row = next(item for item in mixed["package_costs"] if item["package_id"] == package)
            # Paquete e importes son del mismo instante: o todo antes de la escritura, o todo después.
            if mixed["packages"][0]["reference"] == "BUY-01":
                assert (row["purchased"], row["contracted"]) == ("100.00", "1000.00")
            else:
                assert mixed["packages"][0]["reference"] == "BUY-01-B"
                assert (row["purchased"], row["contracted"]) == ("200.00", "1200.00")

            interleave["write"] = None
            after = (await http.get(path)).json()
            assert after["packages"][0]["reference"] == "BUY-01-B"
            after_row = next(item for item in after["package_costs"] if item["package_id"] == package)
            assert (after_row["purchased"], after_row["contracted"]) == ("200.00", "1200.00")
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def test_package_criticality_is_stored_by_hand_and_paints_the_tight_band(monkeypatch):
    """La banda «Justo» depende de un dato guardado, no de un cálculo del camino crítico."""

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner = await _scope(db)
            viewer = await _user(db, owner.tenant, UserRole.VIEWER)
            _, nodes, _ = await _baseline_one(db, owner)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessionmaker() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant_id)})
                try:
                    yield db
                except Exception:
                    await db.rollback()
                    raise

        read_only = False

        async def actor():
            return plan.User(id=viewer.user_id if read_only else owner.author.user_id, tenant_id=owner.tenant,
                             role=UserRole.VIEWER if read_only else UserRole.USER, is_active=True)

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan/packages"
            created = await http.post(path, json={
                "reference": "BUY-CRIT-1", "name": "Synthetic package", "wbs_node_id": str(nodes["2"]),
            })
            assert created.status_code == 201, created.text
            package = created.json()
            # Aditiva y falsa por defecto: ningún paquete cambia de banda al migrar.
            assert package["critical"] is False
            flag_url = f"{path}/{package['id']}/critical"
            assert (await http.put(f"{path}/{uuid4()}/critical", json={"critical": True})).status_code == 404
            read_only = True
            assert (await http.put(flag_url, json={"critical": True})).status_code == 403
            read_only = False
            marked = await http.put(flag_url, json={"critical": True})
            assert marked.status_code == 200, marked.text
            assert marked.json()["critical"] is True

            # El día del proyecto es el de Madrid, el mismo que fecha el plan y la base.
            today = plan._project_today()
            # Plazo acreditado de 20 días más el ciclo de compra del proyecto (15) = 35. La fecha
            # en obra a 45 deja «comprar antes de» a 10 días: por debajo del 50 % (17,5) pero por
            # encima del 25 % (8,75), que es justo lo que separa la banda crítica de la estándar.
            async with sessionmaker() as db:
                await db.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                                 {"tenant": str(owner.tenant)})
                # El orden guardado es obligatorio: sin él el plan no calcula «comprar antes de»
                # (no suma etapas en serie a ciegas). La cadena es fabricación → inspección →
                # transporte → aduana, y fabricación puede arrancar en adjudicación.
                cadena = (
                    ("fabrication", 10, []),
                    ("inspection_or_fat", 3, ["fabrication"]),
                    ("transport", 4, ["inspection_or_fat"]),
                    ("customs", 3, ["transport"]),
                )
                for stage, days, predecessors in cadena:
                    await db.execute(text("""
                        INSERT INTO procurement_package_route_steps
                            (id, tenant_id, project_id, package_id, stage, calendar_days, evidence_origin,
                             evidence_ref, predecessors, recorded_by)
                        VALUES (:id, :tenant, :project, :package, :stage, :days, 'user_confirmed',
                                'confirmacion sintetica', :predecessors, :actor)
                    """), {"id": uuid4(), "tenant": owner.tenant, "project": owner.project,
                           "package": package["id"], "stage": stage, "days": days,
                           "predecessors": predecessors, "actor": owner.author.user_id})
                # Una confirmación siempre se apoya en un vínculo aprobado: sin él, el plan
                # deja de dar la fecha por buena, que es la regla que se prueba aquí al lado.
                link_event = uuid4()
                await db.execute(text("""
                    INSERT INTO project_events (event_id, project_id, tenant_id, event_type, payload,
                                                evidence_refs, occurred_at)
                    VALUES (:event, :project, :tenant, 'schedule.link.approved', :payload,
                            '[]'::jsonb, now())
                """), {"event": link_event, "project": owner.project, "tenant": owner.tenant,
                       "payload": json.dumps({"wbs_node_id": str(package["wbs"]["node_id"]),
                                              "wbs_baseline_id": str(package["wbs"]["baseline_id"])})})
                await db.execute(text("""
                    UPDATE procurement_packages
                    SET required_on_site = :on_site, timing_confirmed_at = now(), timing_confirmed_by = :actor,
                        route_order_evidence_origin = 'user_confirmed',
                        route_order_evidence_ref = 'confirmacion sintetica',
                        need_activity_link_event_id = :link
                    WHERE id = :package
                """), {"on_site": today + timedelta(days=45), "actor": owner.author.user_id,
                       "package": package["id"], "link": link_event})
                await db.commit()

            plan_url = f"/projects/{owner.project}/procurement-plan"
            marked_plan = (await http.get(plan_url)).json()
            assert marked_plan["packages"][0]["critical"] is True
            # Los días se cuentan contra el «as_of» que devuelve el propio plan, así la aserción
            # no depende del reloj de la máquina.
            expected_days = ((today + timedelta(days=10)) - date.fromisoformat(marked_plan["as_of"])).days
            assert marked_plan["deadlines"][0]["days_remaining"] == expected_days
            assert marked_plan["deadlines"][0]["band"] == "tight"  # por debajo del 50 % del plazo acreditado
            assert (await http.put(flag_url, json={"critical": False})).status_code == 200
            standard_plan = (await http.get(plan_url)).json()
            assert standard_plan["packages"][0]["critical"] is False
            assert standard_plan["deadlines"][0]["days_remaining"] == expected_days
            assert standard_plan["deadlines"][0]["band"] == "on_time"  # el mismo plazo, umbral del 25 %
    finally:
        await engine.dispose()
        await _drop_scratch_database()
