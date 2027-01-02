"""C2 (2b): the three amounts round-trip through the HTTP plan on migrated PostgreSQL.

Contracted parts, approved cost baseline lines and the purchased amount are read and
written through the real routes, against a real database, with the same scratch harness
the plan API test uses.
"""

from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.core.auth.models import UserRole
from src.documents.adapters.storage.local_file_storage_service import LocalFileStorageService
from src.procurement.adapters.http import package_plan_router as plan
from tests.integration.budget_forecast.test_budget_forecast_pg import upload_revision
from tests.integration.product_control.test_adr025_wbs_legacy_data_migration import (
    SCRATCH_DSN,
    _alembic,
    _drop_scratch_database,
    _recreate_scratch_database,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _project, _scope, _user
from tests.modules.integration.test_pc2a2_wbs_governed_apply import _baseline_one

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]

CONTRACTED = "3.2"
COST_PARTS = (("3.2.1", "800.00", CONTRACTED), ("3.2.2", "100.00", CONTRACTED), ("9.9", "50.00", None))


async def _seed_budget(db, storage, owner, actor: UUID) -> None:
    """One approved contracted part and three approved cost lines, as the parser leaves them."""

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
            VALUES (:t, :p, :role, :r, :code, :amount, 'EUR', 'A1')
        """), {"t": owner.tenant, "p": owner.project, "role": role, "r": revision.revision_id,
               "code": CONTRACTED, "amount": "1000.00" if role == "contracted" else "0.00"})
        if role == "cost_baseline":
            for code, amount, _ in COST_PARTS:
                await db.execute(text("""
                    INSERT INTO budget_forecast_lines
                        (tenant_id, project_id, role, revision_id, item_code, amount, currency, locator)
                    VALUES (:t, :p, 'cost_baseline', :r, :code, :amount, 'EUR', 'A1')
                """), {"t": owner.tenant, "p": owner.project, "r": revision.revision_id,
                       "code": code, "amount": amount})
    await db.commit()


async def _seed_negative_rows(db, owner) -> None:
    """A negative adjustment as the importer leaves it: a contracted part and a cost line below zero."""

    revision = (await db.execute(text("""
        SELECT revision_id FROM budget_forecast_lines
        WHERE tenant_id = :t AND project_id = :p AND role = 'contracted'
        LIMIT 1
    """), {"t": owner.tenant, "p": owner.project})).scalar_one()
    for role, code, amount in (("contracted", "3.4", "-200.00"), ("cost_baseline", "3.4.1", "-50.00")):
        await db.execute(text("""
            INSERT INTO budget_forecast_lines
                (tenant_id, project_id, role, revision_id, item_code, amount, currency, locator)
            VALUES (:t, :p, :role, :r, :code, :amount, 'EUR', 'A2')
        """), {"t": owner.tenant, "p": owner.project, "role": role, "r": revision,
               "code": code, "amount": amount})
    await db.commit()


async def _link_contracted_part(db, owner, package_id: UUID, actor: UUID) -> None:
    """The contracted part of the package; today it comes from the plan import, not the API."""

    await db.execute(text("""
        INSERT INTO procurement_package_budget_lines
            (id, tenant_id, project_id, package_id, role, item_code, created_by)
        VALUES (:id, :t, :p, :pkg, 'contracted', :code, :actor)
    """), {"id": uuid4(), "t": owner.tenant, "p": owner.project, "pkg": package_id,
           "code": CONTRACTED, "actor": actor})
    await db.commit()


async def test_the_three_amounts_round_trip_and_never_mix(monkeypatch, tmp_path):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalFileStorageService(base_dir=tmp_path)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner, outsider = await _scope(db), await _scope(db)
            other_project = await _project(db, owner.tenant)
            viewer = await _user(db, owner.tenant, UserRole.VIEWER)
            _, nodes, baseline = await _baseline_one(db, owner)
            _, outsider_nodes, _ = await _baseline_one(db, outsider)
            await _seed_budget(db, storage, owner, owner.author.user_id)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessionmaker() as db:
                await db.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(tenant_id)},
                )
                try:
                    yield db
                except Exception:
                    await db.rollback()
                    raise

        state = {"read_only": False}

        async def actor():
            return plan.User(
                id=viewer.user_id if state["read_only"] else owner.author.user_id,
                tenant_id=owner.tenant,
                role=UserRole.VIEWER if state["read_only"] else UserRole.USER,
                is_active=True,
            )

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan"
            foreign = f"/projects/{outsider.project}/procurement-plan"
            created = await http.post(path + "/packages", json={
                "reference": "BUY-01", "name": "Piping", "wbs_node_id": str(nodes["2"]),
                "components": [{"reference": "A", "name": "Supply", "strategy": "own_supply"}],
            })
            assert created.status_code == 201, created.text
            package = created.json()["id"]
            costs_url = f"{path}/packages/{package}/costs"
            amount_url = f"{path}/packages/{package}/amount"
            async with sessionmaker() as db:
                await _link_contracted_part(db, owner, UUID(package), owner.author.user_id)

            empty = (await http.get(costs_url)).json()
            assert empty["contracted"] == "1000.00"
            assert empty["forecast"] is None and empty["purchased"] is None
            assert empty["variance_vs_forecast"] is None and empty["margin_vs_contracted"] is None
            assert empty["unbudgeted_cost"] is None and empty["lines"] == []

            # Las partidas contratadas: solo el rol `contracted` del proyecto, con dos decimales
            # (la base guarda seis), y la lista no cruza proyectos ni inquilinos.
            parts_url = f"{path}/contracted-parts"
            listed = await http.get(parts_url)
            assert listed.status_code == 200, listed.text
            assert listed.json()["parts"] == [
                {"item_code": CONTRACTED, "description": None, "amount": "1000.00", "currency": "EUR"},
            ]
            assert (
                await http.get(f"/projects/{other_project}/procurement-plan/contracted-parts")
            ).json()["parts"] == []
            assert (await http.get(foreign + "/contracted-parts")).status_code == 404
            assert (await http.get(f"/projects/{uuid4()}/procurement-plan/contracted-parts")).status_code == 404
            # Leer la lista es leer el plan: no exige permiso de edición.
            state["read_only"] = True
            assert (await http.get(parts_url)).status_code == 200
            state["read_only"] = False

            state["read_only"] = True
            assert (await http.put(amount_url, json={"amount": "950.00"})).status_code == 403
            assert (await http.post(costs_url, json={"item_code": "3.2.1", "parent_item_code": CONTRACTED})).status_code == 403
            state["read_only"] = False

            assert (await http.put(foreign + f"/packages/{package}/amount", json={"amount": "1.00"})).status_code == 404
            bought = await http.put(amount_url, json={"amount": "950.00", "currency": "EUR"})
            assert bought.status_code == 200, bought.text
            assert bought.json()["purchased"] == "950.00"
            assert bought.json()["margin_vs_contracted"] == "50.00"
            assert bought.json()["forecast"] is None and bought.json()["variance_vs_forecast"] is None

            linked = await http.post(costs_url, json={"item_code": "3.2.1", "parent_item_code": CONTRACTED})
            assert linked.status_code == 201, linked.text
            assert linked.json()["forecast"] == "800.00"
            assert linked.json()["unbudgeted_cost"] is None
            assert [line["item_code"] for line in linked.json()["lines"]] == ["3.2.1"]
            assert linked.json()["lines"][0]["parent_item_code"] == CONTRACTED

            assert (await http.post(costs_url, json={"item_code": "3.2.1", "parent_item_code": CONTRACTED})).status_code == 409
            assert (await http.post(costs_url, json={"item_code": "7.7"})).status_code == 422
            assert (await http.post(costs_url, json={"item_code": "3.2.2", "parent_item_code": "9.9"})).status_code == 422

            loose = await http.post(costs_url, json={"item_code": "9.9"})
            assert loose.status_code == 201, loose.text
            assert loose.json()["forecast"] == "850.00"
            assert loose.json()["unbudgeted_cost"] == "50.00"
            assert loose.json()["variance_vs_forecast"] == "100.00"
            assert loose.json()["margin_vs_contracted"] == "50.00"

            plan_body = (await http.get(path)).json()
            by_package = {row["package_id"]: row for row in plan_body["package_costs"]}
            assert by_package[package]["forecast"] == "850.00"
            assert by_package[package]["purchased"] == "950.00"
            assert by_package[package]["unbudgeted_cost"] == "50.00"
            assert [row["node_id"] for row in plan_body["node_costs"]] == [str(nodes["2"])]
            assert plan_body["node_costs"][0]["contracted"] == "1000.00"

            assert (await http.delete(f"{costs_url}/9.9")).status_code == 204
            assert (await http.delete(f"{costs_url}/9.9")).status_code == 404
            after = (await http.get(costs_url)).json()
            assert after["forecast"] == "800.00" and after["unbudgeted_cost"] is None
    finally:
        await engine.dispose()
        await _drop_scratch_database()


async def test_un_ajuste_negativo_suma_en_la_ficha_y_en_el_plan(monkeypatch, tmp_path):
    """Una partida y una línea de coste negativas se enlazan por la API y suman, no dan 500."""

    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalFileStorageService(base_dir=tmp_path)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner = await _scope(db)
            _, nodes, _ = await _baseline_one(db, owner)
            await _seed_budget(db, storage, owner, owner.author.user_id)
            await _seed_negative_rows(db, owner)

        @asynccontextmanager
        async def scoped_session(tenant_id):
            async with sessionmaker() as db:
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
            return plan.User(
                id=owner.author.user_id, tenant_id=owner.tenant,
                role=UserRole.USER, is_active=True,
            )

        monkeypatch.setattr(plan, "get_session_with_tenant", scoped_session)
        app = FastAPI()
        app.include_router(plan.router)
        app.dependency_overrides[plan.get_current_user] = actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            path = f"/projects/{owner.project}/procurement-plan"
            created = await http.post(path + "/packages", json={
                "reference": "BUY-03", "name": "Ajustes", "wbs_node_id": str(nodes["2"]),
                "components": [{"reference": "A", "name": "Supply", "strategy": "own_supply"}],
            })
            assert created.status_code == 201, created.text
            package = created.json()["id"]
            parts_url = f"{path}/packages/{package}/contracted-parts"
            costs_url = f"{path}/packages/{package}/costs"

            # La partida positiva y la negativa se enlazan como cualquier otra; su importe se lee tal cual.
            assert (await http.post(parts_url, json={"item_code": CONTRACTED})).status_code == 201
            linked_part = await http.post(parts_url, json={"item_code": "3.4"})
            assert linked_part.status_code == 201, linked_part.text
            assert [part["amount"] for part in linked_part.json()["parts"]] == ["1000.00", "-200.00"]

            # La línea de coste negativa también se enlaza.
            linked_line = await http.post(costs_url, json={"item_code": "3.4.1", "parent_item_code": "3.4"})
            assert linked_line.status_code == 201, linked_line.text

            # Los importes suman: 1000.00 + (-200.00) contratado, y (-50.00) de previsión.
            detail = await http.get(costs_url)
            assert detail.status_code == 200, detail.text
            assert detail.json()["contracted"] == "800.00"
            assert detail.json()["forecast"] == "-50.00"

            priced = await http.put(f"{path}/packages/{package}/amount",
                                    json={"amount": "1000.00", "currency": "EUR"})
            assert priced.status_code == 200, priced.text
            assert priced.json()["margin_vs_contracted"] == "-200.00"

            # El plan entero se sigue leyendo (la ruta que también daba 500).
            plan_body = await http.get(path)
            assert plan_body.status_code == 200, plan_body.text
            by_package = {row["package_id"]: row for row in plan_body.json()["package_costs"]}
            assert by_package[package]["contracted"] == "800.00"
    finally:
        await engine.dispose()
        await _drop_scratch_database()
