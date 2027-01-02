"""El plan enseña el límite confirmado y lo calcula solo con la confirmación persistida."""

from datetime import UTC, date, datetime
from uuid import UUID

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.domain.package_deadlines import (
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import SupplyPath, supply_buy_by

PROJECT = UUID(int=1)
PACKAGE = UUID(int=10)
NODE = UUID(int=20)
BASELINE = UUID(int=30)
EDITOR = UUID(int=7)
CONFIRMED_AT = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)
NOT_APPLICABLE = NotApplicable(TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "etapa:no-aplica"))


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
        # El vínculo que sostiene la confirmación sigue siendo el de este nodo y línea base.
        "timing_confirmation_current": True,
        "route_order_evidence_origin": None,
        "route_order_evidence_ref": None,
        # Etapas guardadas con su orden y ciclo de compra del proyecto (D4, por defecto 15).
        "route_steps": None,
        "purchase_cycle_days": 15,
        "critical": False,
    }
    values.update(package)
    return {
        "packages": [values],
        "nodes": [
            {"node_id": str(NODE), "parent_id": None, "code": "3.2", "name": "Montaje", "sort_order": 1}
        ],
    }


ROUTE_STEPS = [
    {
        "stage": "fabrication",
        "calendar_days": 25,
        "evidence_origin": "user_confirmed",
        "evidence_ref": "plazo confirmado",
        "predecessors": [],
    },
    {
        "stage": "inspection_or_fat",
        "calendar_days": 0,
        "evidence_origin": "user_confirmed",
        "evidence_ref": "no aplica en este paquete",
        "predecessors": [],
    },
    {
        "stage": "transport",
        "calendar_days": 0,
        "evidence_origin": "user_confirmed",
        "evidence_ref": "no aplica en este paquete",
        "predecessors": [],
    },
    {
        "stage": "customs",
        "calendar_days": 0,
        "evidence_origin": "user_confirmed",
        "evidence_ref": "no aplica en este paquete",
        "predecessors": [],
    },
]


def test_el_limite_es_la_fecha_en_obra_menos_la_cadena_mas_larga():
    # Ciclo de compra 15 + fabricación 25 = 40 días, con el orden guardado.
    buy_by = supply_buy_by(
        SupplyPath(
            needed_on_site=OnSiteDate(date(2027, 3, 1), TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "obra:1")),
            fabrication=ProcurementDuration(25, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plazo:1")),
            inspection_or_fat=NOT_APPLICABLE,
            transport=NOT_APPLICABLE,
            customs=NOT_APPLICABLE,
            purchase_cycle=ProcurementDuration(15, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "ciclo:1")),
            predecessors={"fabrication": (), "inspection_or_fat": (), "transport": (), "customs": ()},
            order_evidence=TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "orden:1"),
        )
    )
    assert buy_by.limit is not None and buy_by.lead_days == 40
    assert buy_by.limit.value == date(2027, 1, 20)
    assert buy_by.limit.is_estimate is False


def test_sin_fecha_sin_ciclo_o_sin_orden_no_hay_limite():
    base = {
        "needed_on_site": OnSiteDate(date(2027, 3, 1), TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "obra:1")),
        "fabrication": ProcurementDuration(25, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plazo:1")),
        "inspection_or_fat": NOT_APPLICABLE,
        "transport": NOT_APPLICABLE,
        "customs": NOT_APPLICABLE,
        "order_evidence": TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "orden:1"),
    }
    orden = {"fabrication": (), "inspection_or_fat": (), "transport": (), "customs": ()}
    ciclo = ProcurementDuration(15, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "ciclo:1"))
    assert supply_buy_by(SupplyPath(**base, purchase_cycle=ciclo, predecessors=orden)).limit is not None
    assert supply_buy_by(SupplyPath(**{**base, "needed_on_site": None}, purchase_cycle=ciclo,
                                    predecessors=orden)).missing_inputs == ("needed_on_site",)
    assert supply_buy_by(SupplyPath(**base, purchase_cycle=None,
                                    predecessors=orden)).missing_inputs == ("purchase_cycle",)
    assert supply_buy_by(SupplyPath(**base, purchase_cycle=ciclo, predecessors=None)).missing_inputs == (
        "fabrication.predecessors",
    )


def test_una_estimacion_de_c2pro_se_marca_y_no_cuenta_como_limite_firme():
    buy_by = supply_buy_by(
        SupplyPath(
            needed_on_site=OnSiteDate(date(2027, 3, 1), TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "est:1")),
            fabrication=ProcurementDuration(25, TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "est:2")),
            inspection_or_fat=NOT_APPLICABLE,
            transport=NOT_APPLICABLE,
            customs=NOT_APPLICABLE,
            purchase_cycle=ProcurementDuration(15, TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "est:3")),
            predecessors={"fabrication": (), "inspection_or_fat": (), "transport": (), "customs": ()},
            order_evidence=TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "est:4"),
        )
    )
    assert buy_by.limit is not None and buy_by.limit.is_estimate is True


def test_el_plan_publica_el_limite_confirmado_y_sus_dias_restantes():
    snapshot = _snapshot(
        required_on_site=date(2027, 3, 1),
        timing_confirmed_at=CONFIRMED_AT,
        timing_confirmed_by=EDITOR,
        route_order_evidence_origin="user_confirmed",
        route_order_evidence_ref="confirmado por el jefe de proyecto",
        route_steps=ROUTE_STEPS,
    )
    view = plan._project_plan(snapshot, project_id=PROJECT, as_of=date(2027, 1, 25))
    [deadline] = view.deadlines
    assert deadline.buy_by == date(2027, 1, 20)
    assert deadline.days_remaining == -5
    assert deadline.missing_reason is None
    assert deadline.band is not None and deadline.band.value == "late"


def test_el_plan_no_inventa_limite_cuando_falta_la_confirmacion():
    snapshot = _snapshot(required_on_site=date(2027, 3, 1), route_steps=ROUTE_STEPS)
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
        route_steps=ROUTE_STEPS,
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
        route_steps=ROUTE_STEPS,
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
        route_steps=ROUTE_STEPS,
        critical=False,
    )
    [standard_deadline] = plan._project_plan(
        standard, project_id=PROJECT, as_of=date(2027, 1, 5),
    ).deadlines
    assert standard_deadline.band is not None and standard_deadline.band.value == "on_time"


def test_las_consultas_del_plan_llevan_el_predicado_sustituido_y_sin_marcadores():
    """El predicado se compone al definir cada consulta, no al final del módulo.

    Cuando la sustitución se hacía al final, las sentencias que de verdad se ejecutan se
    quedaban con el marcador literal y PostgreSQL respondía «column ... does not exist».
    """

    from src.procurement.adapters.persistence import package_plan_repository as repository

    for nombre, sql in (
        ("_PACKAGE_ROWS", repository._PACKAGE_ROWS),
        ("_TIMING_ROW", repository._TIMING_ROW),
        ("_READ_PACKAGES", repository._READ_PACKAGES.text),
        ("_TREE_AND_PACKAGES", repository._TREE_AND_PACKAGES.text),
    ):
        assert "__TIMING_CONFIRMATION_CURRENT__" not in sql, nombre
        assert "_RECEIPT_" not in sql, nombre
        assert "timing_confirmation_current" in sql or nombre == "_TREE_AND_PACKAGES", nombre
        # Un paréntesis suelto fue justo lo que rompió la lectura: se comprueba el equilibrio.
        assert sql.count("(") == sql.count(")"), nombre
    # Y la regla es la del servicio que confirma: papel de línea base y una sola en el proyecto.
    assert "'schedule_baseline'" in repository._TIMING_ROW
    assert "count(*)" in repository._TIMING_ROW
