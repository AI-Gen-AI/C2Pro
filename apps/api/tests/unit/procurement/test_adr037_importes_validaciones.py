"""Cobertura de las ramas de rechazo del paquete de importes y del plan de compras.

Solo pruebas: no cambia nada de producción. Cubre las validaciones que la pantalla puede
disparar con datos mal formados y el camino seco del sembrado de la demo.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.procurement.domain.package_cost_summary import CostLineError, from_budget_rows
from src.procurement.domain.package_milestone_alerts import (
    PackageMilestone,
    ProcurementBandConfig,
)
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, purchase_limit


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


class TestPurchaseLimit:
    """«Comprar antes de» solo existe con fecha, plazo y confirmación firmes."""

    def test_sin_fecha_en_obra_no_hay_limite(self):
        assert (
            purchase_limit(
                required_on_site=None,
                lead_days=10,
                confirmed_at=datetime(2026, 12, 1, tzinfo=UTC),
                confirmed_by=uuid4(),
            )
            is None
        )

    def test_un_plazo_negativo_se_rechaza(self):
        with pytest.raises(ValueError):
            purchase_limit(
                required_on_site=date(2027, 3, 1),
                lead_days=-1,
                confirmed_at=datetime(2026, 12, 1, tzinfo=UTC),
                confirmed_by=uuid4(),
            )

    def test_una_confirmacion_sin_zona_se_rechaza(self):
        with pytest.raises(ValueError):
            purchase_limit(
                required_on_site=date(2027, 3, 1),
                lead_days=10,
                confirmed_at=datetime(2026, 12, 1),
                confirmed_by=uuid4(),
            )

    def test_con_todo_confirmado_el_limite_es_la_fecha_menos_el_plazo(self):
        limit = purchase_limit(
            required_on_site=date(2027, 3, 1),
            lead_days=10,
            confirmed_at=datetime(2026, 12, 1, tzinfo=UTC),
            confirmed_by=uuid4(),
        )
        assert limit is not None
        assert limit.value == date(2027, 2, 19)
