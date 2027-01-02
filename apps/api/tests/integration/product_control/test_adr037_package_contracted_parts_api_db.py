"""Las partidas contratadas de un paquete se enlazan y se quitan por la API.

De principio a fin y sin SQL a mano para lo que se está probando: el paquete se crea por su
ruta, la partida se enlaza por la suya, las líneas de coste cuelgan de ella y se quitan por la
suya. El presupuesto contratado del proyecto sí se siembra como lo deja el importador, porque
no hay ruta que lo cree.
"""

from contextlib import asynccontextmanager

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
    _recreate_scratch_database,
)
from tests.integration.product_control.test_adr037_package_costs_api_db import (
    CONTRACTED,
    _seed_budget,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope, _user
from tests.modules.integration.test_pc2a2_wbs_governed_apply import _baseline_one

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not SCRATCH_DSN, reason="requires C2PRO_MIGRATION_SCRATCH_DSN"),
]


async def test_a_package_links_and_unlinks_its_contracted_parts_through_the_api(monkeypatch, tmp_path):
    assert SCRATCH_DSN
    await _recreate_scratch_database()
    engine = create_async_engine(SCRATCH_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalFileStorageService(base_dir=tmp_path)
    try:
        _alembic("upgrade", "head")
        async with sessionmaker() as db:
            owner, outsider = await _scope(db), await _scope(db)
            viewer = await _user(db, owner.tenant, UserRole.VIEWER)
            _, nodes, _ = await _baseline_one(db, owner)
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
                "reference": "BUY-02", "name": "Estructura", "wbs_node_id": str(nodes["2"]),
                "components": [{"reference": "A", "name": "Supply", "strategy": "own_supply"}],
            })
            assert created.status_code == 201, created.text
            package = created.json()["id"]
            parts_url = f"{path}/packages/{package}/contracted-parts"
            costs_url = f"{path}/packages/{package}/costs"

            # Un paquete nuevo no tiene partidas y la lista se puede leer sin permiso de edición.
            assert (await http.get(parts_url)).json()["parts"] == []
            state["read_only"] = True
            assert (await http.get(parts_url)).status_code == 200
            assert (await http.post(parts_url, json={"item_code": CONTRACTED})).status_code == 403
            assert (await http.delete(f"{parts_url}/{CONTRACTED}")).status_code == 403
            state["read_only"] = False

            # Enlazar la partida por su ruta, no por un INSERT de la prueba.
            linked = await http.post(parts_url, json={"item_code": CONTRACTED})
            assert linked.status_code == 201, linked.text
            assert linked.json()["parts"] == [
                {"item_code": CONTRACTED, "description": None, "amount": "1000.00", "currency": "EUR"},
            ]
            assert [part["item_code"] for part in (await http.get(parts_url)).json()["parts"]] == [CONTRACTED]

            # Repetir no duplica y una partida que el proyecto no tiene contratada se rechaza.
            assert (await http.post(parts_url, json={"item_code": CONTRACTED})).status_code == 409
            assert (await http.post(parts_url, json={"item_code": "9.9"})).status_code == 422
            assert (await http.post(parts_url, json={"item_code": "  "})).status_code == 422
            assert (await http.post(foreign + f"/packages/{package}/contracted-parts",
                                    json={"item_code": CONTRACTED})).status_code == 404

            # Una línea de coste cuelga de la partida; mientras cuelgue, la partida no se quita.
            line = await http.post(costs_url, json={"item_code": "3.2.1", "parent_item_code": CONTRACTED})
            assert line.status_code == 201, line.text

            # El margen se acredita también por la API: con la partida enlazada por su ruta y el
            # importe del paquete fijado por la suya, el contratado sale de la partida y no de un
            # INSERT a mano de la prueba.
            amount_url = f"{path}/packages/{package}/amount"
            priced = await http.put(amount_url, json={"amount": "1000.00", "currency": "EUR"})
            assert priced.status_code == 200, priced.text
            assert priced.json()["contracted"] == "1000.00"
            assert priced.json()["purchased"] == "1000.00"
            assert priced.json()["margin_vs_contracted"] == "0.00"
            cheaper = await http.put(amount_url, json={"amount": "950.00", "currency": "EUR"})
            assert cheaper.status_code == 200, cheaper.text
            assert cheaper.json()["contracted"] == "1000.00"
            assert cheaper.json()["margin_vs_contracted"] == "50.00"

            blocked = await http.delete(f"{parts_url}/{CONTRACTED}")
            assert blocked.status_code == 409, blocked.text
            assert (await http.get(parts_url)).json()["parts"][0]["item_code"] == CONTRACTED

            # Se desenlaza la línea y entonces sí se va la partida.
            assert (await http.delete(f"{costs_url}/3.2.1")).status_code == 204
            assert (await http.delete(f"{parts_url}/{CONTRACTED}")).status_code == 204
            assert (await http.get(parts_url)).json()["parts"] == []
            assert (await http.delete(f"{parts_url}/{CONTRACTED}")).status_code == 404

            # El plan sigue leyéndose: sin partida, el paquete se queda sin importe contratado.
            costs = (await http.get(costs_url)).json()
            assert costs["contracted"] is None and costs["lines"] == []
    finally:
        await engine.dispose()
