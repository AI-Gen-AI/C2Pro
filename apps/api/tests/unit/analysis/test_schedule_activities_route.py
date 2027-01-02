"""El selector del paquete lee las filas del cronograma aprobado, y solo lee.

La ruta no aprueba nada: devuelve la actividad, su fecha, el localizador de la fila y la
identidad exacta de la fuente que después exige el POST de aprobación.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.analysis.adapters.http import structured_wbs_link_router as router
from src.health.domain.source_approval import (
    ApprovedScheduleRow,
    MilestoneLink,
    ScheduleBaselineUse,
)


def _user():
    return SimpleNamespace(id=uuid4(), tenant_id=uuid4())


def _receipt(rows):
    return SimpleNamespace(
        document_id=uuid4(),
        evidence=SimpleNamespace(revision_id=uuid4()),
        source=SimpleNamespace(
            family="schedule",
            blob_sha256="a" * 64,
            health_schedule_rows=tuple(rows),
            health_use=ScheduleBaselineUse(
                role="schedule_baseline",
                contract_document_id=uuid4(),
                milestones=(
                    MilestoneLink(key="A6", clause_code="4.1.2", quote_contains="plazo", completion=True),
                ),
            ),
        ),
    )


def _rows():
    return [
        ApprovedScheduleRow(key="A6", date=date(2027, 3, 16), locator="Sheet!2", basis="reference"),
        ApprovedScheduleRow(key="A9", date=date(2027, 6, 15), locator="Sheet!3", basis="reference"),
        # Una previsión no es una fila del cronograma aprobado: no se ofrece para enlazar.
        ApprovedScheduleRow(key="A9", date=date(2027, 7, 1), locator="Sheet!3", basis="forecast"),
    ]


@pytest.mark.asyncio
async def test_devuelve_las_filas_de_referencia_con_su_fuente(monkeypatch):
    receipt = _receipt(_rows())

    async def receipts(*_args, **_kwargs):
        return (receipt,)

    monkeypatch.setattr(router, "read_health_source_receipts", receipts)
    answer = await router.list_approved_schedule_activities(uuid4(), _user(), session=object())

    assert answer.document_id == receipt.document_id
    assert answer.revision_id == receipt.evidence.revision_id
    assert answer.blob_hash == "a" * 64
    assert [(a.activity, a.needed_on_site, a.row_locator) for a in answer.activities] == [
        ("A6", date(2027, 3, 16), "Sheet!2"),
        ("A9", date(2027, 6, 15), "Sheet!3"),
    ]


@pytest.mark.asyncio
async def test_sin_linea_base_aprobada_devuelve_vacio(monkeypatch):
    async def receipts(*_args, **_kwargs):
        return ()

    monkeypatch.setattr(router, "read_health_source_receipts", receipts)
    answer = await router.list_approved_schedule_activities(uuid4(), _user(), session=object())

    assert answer.activities == [] and answer.document_id is None


@pytest.mark.asyncio
async def test_dos_lineas_base_aprobadas_no_se_eligen_por_el_comprador(monkeypatch):
    async def receipts(*_args, **_kwargs):
        return (_receipt(_rows()), _receipt(_rows()))

    monkeypatch.setattr(router, "read_health_source_receipts", receipts)
    with pytest.raises(HTTPException) as caught:
        await router.list_approved_schedule_activities(uuid4(), _user(), session=object())
    assert caught.value.status_code == 409
