"""Cobertura de las ramas de rechazo del paquete de importes y del plan de compras.

Solo pruebas: no cambia nada de producción. Cubre las validaciones que la pantalla puede
disparar con datos mal formados y el camino seco del sembrado de la demo.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from src.procurement.domain.package_cost_summary import CostLineError, from_budget_rows
from src.procurement.domain.package_deadlines import (
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_milestone_alerts import (
    PackageMilestone,
    ProcurementBandConfig,
)
from src.procurement.domain.plan_buy_by import SupplyPath, supply_buy_by
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity


def _milestone(**overrides):
    values = {
        "id": uuid4(),
        "package_id": uuid4(),
        "kind": "purchase",
        "title": "Pedido en firme",
        "due_date": date(2027, 1, 15),
    }
    values.update(overrides)
    return PackageMilestone(**values)


def _activity(**overrides):
    values = {
        "tenant_id": uuid4(),
        "project_id": uuid4(),
        "schedule_revision_id": uuid4(),
        "link_event_id": uuid4(),
        "wbs_baseline_id": uuid4(),
        "wbs_node_id": uuid4(),
        "activity_key": "ACT-1",
        "locator": "1.2.3",
        "approved_start": date(2027, 1, 1),
    }
    values.update(overrides)
    return ApprovedActivity(**values)


class TestCostLineCodes:
    """El código de línea se valida antes de tocar un importe."""

    def test_un_codigo_que_no_es_texto_se_rechaza(self):
        with pytest.raises(CostLineError):
            from_budget_rows(
                purchased=None, rows=[("contracted", 321, Decimal("10.00"), None, "EUR")], currency="EUR"
            )

    def test_un_codigo_con_espacios_alrededor_se_rechaza(self):
        with pytest.raises(CostLineError):
            from_budget_rows(
                purchased=None, rows=[("contracted", " 3.2.1", Decimal("10.00"), None, "EUR")], currency="EUR"
            )

    def test_un_codigo_vacio_se_rechaza(self):
        with pytest.raises(CostLineError):
            from_budget_rows(
                purchased=None, rows=[("contracted", "   ", Decimal("10.00"), None, "EUR")], currency="EUR"
            )


class TestBandConfig:
    """Las bandas de aviso no admiten porcentajes ni días imposibles."""

    def test_un_porcentaje_que_no_es_positivo_se_rechaza(self):
        with pytest.raises(ValueError):
            ProcurementBandConfig(fair_pct=Decimal("0"))

    def test_un_minimo_de_dias_booleano_se_rechaza(self):
        with pytest.raises(ValueError):
            ProcurementBandConfig(min_days=True)


class TestMilestoneValidation:
    """Un hito sin título o con plazo negativo no llega a la pantalla."""

    def test_un_hito_sin_titulo_se_rechaza(self):
        with pytest.raises(ValueError):
            _milestone(title="   ")

    def test_un_plazo_que_no_es_entero_positivo_se_rechaza(self):
        with pytest.raises(ValueError):
            _milestone(lead_time_days=True)


class TestApprovedActivity:
    """La evidencia del cronograma tiene que traer clave y localizador exactos."""

    def test_una_actividad_sin_clave_se_rechaza(self):
        with pytest.raises(ValueError):
            _activity(activity_key=" ")

    def test_una_actividad_sin_localizador_se_rechaza(self):
        with pytest.raises(ValueError):
            _activity(locator="")


NOT_APPLICABLE = NotApplicable(TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "etapa:no-aplica"))


def _limite(*, on_site: date | None, days: int) -> object:
    return supply_buy_by(
        SupplyPath(
            needed_on_site=(
                OnSiteDate(on_site, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "obra:1"))
                if on_site is not None
                else None
            ),
            fabrication=NOT_APPLICABLE,
            inspection_or_fat=NOT_APPLICABLE,
            transport=ProcurementDuration(days, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plazo:1")),
            customs=NOT_APPLICABLE,
            purchase_cycle=ProcurementDuration(0, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "ciclo:1")),
            predecessors={"fabrication": (), "inspection_or_fat": (), "transport": (), "customs": ()},
            order_evidence=TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "orden:1"),
        )
    )


class TestPurchaseLimit:
    """«Comprar antes de» es una sola regla: sin fecha en obra no hay límite."""

    def test_sin_fecha_en_obra_no_hay_limite(self):
        assert _limite(on_site=None, days=10).limit is None

    def test_un_plazo_negativo_se_rechaza(self):
        with pytest.raises(ValueError):
            ProcurementDuration(-1, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plazo:1"))

    def test_con_todo_confirmado_el_limite_es_la_fecha_menos_el_plazo(self):
        limit = _limite(on_site=date(2027, 3, 1), days=10).limit
        assert limit is not None
        assert limit.value == date(2027, 2, 19)
