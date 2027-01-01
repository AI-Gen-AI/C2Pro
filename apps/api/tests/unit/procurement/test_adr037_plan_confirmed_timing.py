"""El plan enseña el límite confirmado y lo calcula solo con la confirmación persistida."""

from datetime import UTC, date, datetime
from uuid import UUID

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.domain.package_deadlines import ProcurementTimingOrigin
from src.procurement.domain.plan_timing_confirmation import purchase_limit

PROJECT = UUID(int=1)
PACKAGE = UUID(int=10)
NODE = UUID(int=20)
BASELINE = UUID(int=30)
EDITOR = UUID(int=7)
CONFIRMED_AT = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)


def _snapshot(**package: object) -> dict[str, object]:
    values: dict[str, object] = {
        "id": PACKAGE,
        "reference": "C-1",
        "name": "Paquete",
        "incoterm_code": None,
        "incoterm_place": None,
        "wbs_node_id": NODE,
        "wbs_code": "3.2",
        "wbs_name": "Montaje",
        "baseline_id": BASELINE,
        "baseline_no": 1,
        "components": [],
        "wbs_history": [],
        "status_history": [],
        "required_on_site": None,
        "timing_confirmed_at": None,
        "timing_confirmed_by": None,
        "route_order_evidence_origin": None,
        "route_order_evidence_ref": None,
        "lead_days": None,
        "critical": False,
    }
    values.update(package)
    return {
        "packages": [values],
        "nodes": [
            {"node_id": str(NODE), "parent_id": None, "code": "3.2", "name": "Montaje", "sort_order": 1}
        ],
    }


def test_el_limite_es_la_fecha_en_obra_menos_el_plazo_confirmado():
    limit = purchase_limit(
        required_on_site=date(2027, 3, 1),
        lead_days=40,
        confirmed_at=CONFIRMED_AT,
        confirmed_by=EDITOR,
    )
    assert limit is not None
    assert limit.value == date(2027, 1, 20)
    assert limit.is_estimate is False
    assert limit.sources[0].origin is ProcurementTimingOrigin.USER_CONFIRMED


def test_sin_confirmacion_no_hay_limite_aunque_haya_fecha_y_plazo():
    assert (
        purchase_limit(
            required_on_site=date(2027, 3, 1), lead_days=40, confirmed_at=None, confirmed_by=None
        )
        is None
    )
    assert (
        purchase_limit(
            required_on_site=date(2027, 3, 1),
            lead_days=None,
            confirmed_at=CONFIRMED_AT,
            confirmed_by=EDITOR,
        )
        is None
    )
    assert (
        purchase_limit(
            required_on_site=None, lead_days=40, confirmed_at=CONFIRMED_AT, confirmed_by=EDITOR
        )
        is None
    )


def test_una_estimacion_de_c2pro_se_marca_y_no_cuenta_como_limite_firme():
    limit = purchase_limit(
        required_on_site=date(2027, 3, 1),
        lead_days=10,
        confirmed_at=CONFIRMED_AT,
        confirmed_by=EDITOR,
        evidence_origin=ProcurementTimingOrigin.C2PRO_ESTIMATE,
    )
    assert limit is not None and limit.is_estimate is True


def test_el_plan_publica_el_limite_confirmado_y_sus_dias_restantes():
    snapshot = _snapshot(
        required_on_site=date(2027, 3, 1),
        timing_confirmed_at=CONFIRMED_AT,
        timing_confirmed_by=EDITOR,
        route_order_evidence_origin="user_confirmed",
        route_order_evidence_ref="confirmado por el jefe de proyecto",
        lead_days=40,
    )
    view = plan._project_plan(snapshot, project_id=PROJECT, as_of=date(2027, 1, 25))
    [deadline] = view.deadlines
    assert deadline.buy_by == date(2027, 1, 20)
    assert deadline.days_remaining == -5
    assert deadline.missing_reason is None
    assert deadline.band is not None and deadline.band.value == "late"


def test_el_plan_no_inventa_limite_cuando_falta_la_confirmacion():
    snapshot = _snapshot(required_on_site=date(2027, 3, 1), lead_days=40)
    view = plan._project_plan(snapshot, project_id=PROJECT, as_of=date(2027, 1, 25))
    [deadline] = view.deadlines
    assert deadline.buy_by is None
    assert deadline.days_remaining is None
    assert deadline.band is None
    assert deadline.missing_reason == "timing_not_confirmed"


def test_un_paquete_comprado_no_entra_en_el_calendario_ni_lleva_banda():
    snapshot = _snapshot(
        required_on_site=date(2027, 3, 1),
        timing_confirmed_at=CONFIRMED_AT,
        timing_confirmed_by=EDITOR,
        lead_days=40,
        status_history=[
            {
                "id": UUID(int=99),
                "status": "order_issued",
                "effective_on": date(2027, 1, 10),
                "recorded_at": CONFIRMED_AT,
                "actor_id": EDITOR,
            }
        ],
    )
    view = plan._project_plan(snapshot, project_id=PROJECT, as_of=date(2027, 1, 25))
    [deadline] = view.deadlines
    assert deadline.purchased is True
    assert deadline.band is None


def test_el_snapshot_del_jsonb_trae_la_fecha_y_la_marca_como_texto():
    """El plan lee el snapshot de jsonb: la fecha y la marca llegan como texto, no como tipos."""

    snapshot = _snapshot(
        required_on_site="2027-03-01",
        timing_confirmed_at="2026-12-28T03:00:00+00:00",
        timing_confirmed_by=str(EDITOR),
        route_order_evidence_origin="user_confirmed",
        route_order_evidence_ref="confirmado por el jefe de proyecto",
        lead_days=40,
        critical=True,
    )
    view = plan._project_plan(snapshot, project_id=PROJECT, as_of=date(2027, 1, 5))
    [deadline] = view.deadlines
    assert deadline.buy_by == date(2027, 1, 20)
    assert deadline.days_remaining == 15
    assert deadline.band is not None and deadline.band.value == "tight"  # 15 de 40 días: por debajo del 50 %

    standard = _snapshot(
        required_on_site="2027-03-01",
        timing_confirmed_at="2026-12-28T03:00:00+00:00",
        timing_confirmed_by=str(EDITOR),
        route_order_evidence_origin="user_confirmed",
        route_order_evidence_ref="confirmado por el jefe de proyecto",
        lead_days=40,
        critical=False,
    )
    [standard_deadline] = plan._project_plan(
        standard, project_id=PROJECT, as_of=date(2027, 1, 5),
    ).deadlines
    assert standard_deadline.band is not None and standard_deadline.band.value == "on_time"
