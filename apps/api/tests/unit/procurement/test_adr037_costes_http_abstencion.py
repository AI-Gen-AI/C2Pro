"""Las rutas de importes: qué contestan cuando el paquete, la línea o la moneda no están."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.procurement.adapters.http import package_plan_router as plan

D = Decimal


def _repo(*, rows: dict | None = None, set_amount=None, link: str | None = "linked", unlink: bool = True):
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    return SimpleNamespace(
        db=db,
        read_cost_rows=AsyncMock(return_value=rows if rows is not None else {}),
        set_amount=AsyncMock(return_value=set_amount),
        link_cost_line=AsyncMock(return_value=link),
        unlink_cost_line=AsyncMock(return_value=unlink),
    )


def _cost_row(currency: str | None = "EUR") -> dict[str, object]:
    return {
        "amount": D("90.00"),
        "currency": currency,
        "rows": [
            ("contracted", "3.2", D("100.00"), None, "EUR"),
            ("cost_baseline", "3.2.1", D("70.00"), "3.2", "EUR"),
        ],
    }


@pytest.mark.asyncio
async def test_leer_importes_sin_paquete_da_404():
    package_id = uuid4()
    with pytest.raises(HTTPException) as exc:
        await plan.read_package_costs(package_id=package_id, repo=_repo(rows={}))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_leer_importes_devuelve_la_moneda_acreditada():
    package_id = uuid4()
    detail = await plan.read_package_costs(package_id=package_id, repo=_repo(rows={package_id: _cost_row()}))
    assert detail.currency == "EUR"
    assert detail.contracted == D("100.00")


@pytest.mark.asyncio
async def test_leer_importes_de_un_paquete_sin_moneda_no_supone_eur():
    package_id = uuid4()
    detail = await plan.read_package_costs(
        package_id=package_id, repo=_repo(rows={package_id: _cost_row(currency=None)})
    )
    assert detail.currency == ""
    assert detail.contracted is None and detail.forecast is None


@pytest.mark.asyncio
async def test_una_partida_contratada_negativa_deja_los_importes_sin_dato_y_no_rompe_la_ficha():
    package_id = uuid4()
    row = {
        "amount": D("90.00"),
        "currency": "EUR",
        "rows": [
            ("contracted", "3.2", D("1000.00"), None, "EUR"),
            ("contracted", "3.3", D("-200.00"), None, "EUR"),
            ("cost_baseline", "3.2.1", D("70.00"), "3.2", "EUR"),
        ],
    }
    detail = await plan.read_package_costs(package_id=package_id, repo=_repo(rows={package_id: row}))
    assert detail.currency == "EUR"
    assert detail.contracted is None and detail.forecast is None
    assert detail.purchased is None and detail.margin_vs_contracted is None
    # La línea de coste se sigue viendo: lo que no se puede es sumar la partida.
    assert [line.item_code for line in detail.lines] == ["3.2.1"]


@pytest.mark.asyncio
async def test_fijar_importe_sin_paquete_da_404_y_no_confirma():
    repo = _repo(set_amount=None)
    with pytest.raises(HTTPException) as exc:
        await plan.set_package_amount(
            package_id=uuid4(), body=plan.SetPackageAmount(amount=D("10.00"), currency="EUR"), repo=repo
        )
    assert exc.value.status_code == 404
    repo.db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_fijar_importe_confirma_y_devuelve_el_detalle():
    package_id = uuid4()
    repo = _repo(rows={package_id: _cost_row()}, set_amount=package_id)
    detail = await plan.set_package_amount(
        package_id=package_id, body=plan.SetPackageAmount(amount=D("90.00"), currency="EUR"), repo=repo
    )
    assert detail.purchased == D("90.00")
    repo.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_ligar_linea_sin_paquete_da_404():
    with pytest.raises(HTTPException) as exc:
        await plan.link_package_cost_line(
            package_id=uuid4(),
            body=plan.LinkPackageCostLine(item_code="3.2.1"),
            actor=SimpleNamespace(id=uuid4()),
            repo=_repo(rows={}),
        )
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    ("outcome", "code"),
    [("unknown_line", 422), ("parent_not_contracted", 422), ("already_linked", 409)],
)
@pytest.mark.asyncio
async def test_ligar_linea_con_un_codigo_que_no_vale_lo_dice(outcome, code):
    package_id = uuid4()
    with pytest.raises(HTTPException) as exc:
        await plan.link_package_cost_line(
            package_id=package_id,
            body=plan.LinkPackageCostLine(item_code="3.2.1"),
            actor=SimpleNamespace(id=uuid4()),
            repo=_repo(rows={package_id: _cost_row()}, link=outcome),
        )
    assert exc.value.status_code == code


@pytest.mark.asyncio
async def test_ligar_linea_valida_confirma_y_devuelve_el_detalle():
    package_id = uuid4()
    repo = _repo(rows={package_id: _cost_row()}, link="linked")
    detail = await plan.link_package_cost_line(
        package_id=package_id,
        body=plan.LinkPackageCostLine(item_code="3.2.1", parent_item_code="3.2"),
        actor=SimpleNamespace(id=uuid4()),
        repo=repo,
    )
    assert [line.item_code for line in detail.lines] == ["3.2.1"]
    repo.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_soltar_linea_que_no_esta_ligada_da_404_y_la_que_esta_confirma():
    package_id = uuid4()
    with pytest.raises(HTTPException) as exc:
        await plan.unlink_package_cost_line(
            package_id=package_id, item_code="3.2.1", repo=_repo(unlink=False)
        )
    assert exc.value.status_code == 404

    repo = _repo(unlink=True)
    response = await plan.unlink_package_cost_line(package_id=package_id, item_code="3.2.1", repo=repo)
    assert response.status_code == 204
    repo.db.commit.assert_awaited()
