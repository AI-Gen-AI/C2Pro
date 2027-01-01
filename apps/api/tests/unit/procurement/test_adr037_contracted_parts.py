"""Partidas contratadas del proyecto: de dónde salen y cómo se sirven.

Es la lista de la que cuelga cada línea de coste del paquete: solo las líneas del rol
`contracted` del proyecto, con el importe en céntimos (la base guarda seis decimales) y sin
mezclar inquilinos ni proyectos.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository

D = Decimal


class _Result:
    """Lo que devuelve `db.execute`: una lista de filas con acceso por nombre."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> list[dict[str, object]]:
        return self._rows


def _db(rows: list[dict[str, object]]) -> SimpleNamespace:
    return SimpleNamespace(execute=AsyncMock(return_value=_Result(rows)))


@pytest.mark.asyncio
async def test_la_lista_sale_con_dos_decimales_aunque_la_base_guarde_seis():
    repo = PackagePlanRepository(
        _db([{"item_code": "3.2", "description": "Estructura", "amount": D("1000.000000"), "currency": "EUR"}]),
        uuid4(),
        uuid4(),
    )

    parts = await repo.read_contracted_parts()

    assert parts == [
        {"item_code": "3.2", "description": "Estructura", "amount": D("1000.00"), "currency": "EUR"}
    ]


@pytest.mark.asyncio
async def test_la_consulta_pide_solo_lo_contratado_del_proyecto():
    tenant, project = uuid4(), uuid4()
    db = _db([])
    repo = PackagePlanRepository(db, tenant, project)

    await repo.read_contracted_parts()

    statement, params = db.execute.await_args.args
    sql = str(statement)
    assert "role = 'contracted'" in sql
    assert "tenant_id = :tenant" in sql
    assert "project_id = :project" in sql
    assert params == {"tenant": tenant, "project": project}


@pytest.mark.asyncio
async def test_la_ruta_sirve_las_partidas_tal_cual_las_lee_el_repositorio():
    repo = SimpleNamespace(
        read_contracted_parts=AsyncMock(
            return_value=[
                {"item_code": "3.2", "description": None, "amount": D("1000.00"), "currency": "EUR"},
                {"item_code": "3.3", "description": "Montaje", "amount": D("2500.00"), "currency": "EUR"},
            ]
        )
    )

    body = await plan.read_contracted_parts(repo=repo)

    assert [part.item_code for part in body.parts] == ["3.2", "3.3"]
    assert body.parts[0].description is None
    assert body.parts[1].amount == D("2500.00")


def test_el_importe_viaja_en_json_con_dos_decimales():
    part = plan.ContractedPart(item_code="3.2", amount=D("1000.00"), currency="EUR")

    assert part.model_dump_json() == (
        '{"item_code":"3.2","description":null,"amount":"1000.00","currency":"EUR"}'
    )
