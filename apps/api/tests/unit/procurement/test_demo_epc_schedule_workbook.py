"""El cronograma sintético de la demo se escribe como lo lee el lector canónico.

La cabecera, el formato de fecha y una fila por actividad con fecha son lo que decide si el
documento sirve para aprobar y enlazar; si cambia el formato, esto lo dice antes que la demo.
"""

from __future__ import annotations

import io
from datetime import date
from uuid import uuid4

import openpyxl

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES
from scripts.seed_demo_epc_schedule import (
    COMPLETION_ACTIVITY,
    SCHEDULE_HEADER,
    schedule_rows,
    sheet_activities,
    workbook_bytes,
)


def _nodes() -> dict[str, object]:
    return {item.reference: uuid4() for item in DEMO_PACKAGES}


def test_una_fila_por_actividad_con_fecha_y_su_nodo():
    nodes = _nodes()
    rows = schedule_rows(DEMO_PACKAGES, nodes)

    con_fecha = [item for item in DEMO_PACKAGES if item.activity_key and item.required_on_site]
    # Las filas de compra, en el orden de la ficha, y una de fin de obra al final.
    assert [row.activity for row in rows] == [item.activity_key for item in con_fecha] + [COMPLETION_ACTIVITY]
    assert [row.start for row in rows] == [item.required_on_site for item in con_fecha] + [
        max(item.required_on_site for item in con_fecha)
    ]
    ultima = max(con_fecha, key=lambda item: item.required_on_site)
    assert [row.node for row in rows] == [nodes[item.reference] for item in con_fecha] + [
        nodes[ultima.reference]
    ]
    # P-05 no tiene fecha ni actividad en la ficha: no se inventa una fila.
    assert "P-05" not in {row.task.split(" · ")[0] for row in rows}


def test_el_xlsx_lleva_la_cabecera_y_las_fechas_que_lee_el_lector_canonico():
    rows = schedule_rows(DEMO_PACKAGES, _nodes())
    book = openpyxl.load_workbook(io.BytesIO(workbook_bytes(rows)))
    sheet = book.active
    assert sheet is not None
    values = list(sheet.values)
    assert tuple(values[0]) == SCHEDULE_HEADER
    assert len(values) == len(rows) + 1
    for (task, start, end, duration, activity, node), row in zip(values[1:], rows, strict=True):
        assert task == row.task
        assert start == row.start.isoformat()
        assert end == row.end.isoformat()
        assert duration == row.duration
        assert activity == row.activity
        assert node == str(row.node)


def test_las_fechas_del_documento_son_las_de_la_ficha():
    rows = schedule_rows(DEMO_PACKAGES, _nodes())
    por_actividad = sheet_activities(rows)
    ficha = {item.activity_key: item.required_on_site for item in DEMO_PACKAGES if item.activity_key}
    assert por_actividad == {
        **{k: v for k, v in ficha.items() if v is not None},
        COMPLETION_ACTIVITY: max(v for v in ficha.values() if v is not None),
    }
    # Las cinco actividades de la demo, con sus fechas, en el documento.
    assert por_actividad == {
        COMPLETION_ACTIVITY: date(2027, 6, 15),
        "A6": date(2027, 3, 16),
        "A9": date(2027, 6, 15),
        "A5": date(2027, 3, 10),
        "A4": date(2027, 1, 13),
        "A2": date(2026, 12, 10),
    }
