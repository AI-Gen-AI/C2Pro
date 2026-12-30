"""Las validaciones que rechazan datos imposibles: bandas, hitos, actividades y plazos."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from src.procurement.domain.package_milestone_alerts import PackageMilestone, ProcurementBandConfig
from src.procurement.domain.package_deadlines import (
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import persisted_purchase_anchors
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, TimingScope

D = Decimal
CONFIRMED_AT = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)
EDITOR = UUID(int=7)


def _activity(**overrides: object) -> ApprovedActivity:
    values: dict[str, object] = {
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


def _milestone(**overrides: object) -> PackageMilestone:
    values: dict[str, object] = {
        "id": uuid4(),
        "package_id": uuid4(),
        "kind": "delivery",
        "title": "Entrega",
        "due_date": date(2027, 2, 1),
    }
    values.update(overrides)
    return PackageMilestone(**values)


@pytest.mark.parametrize("bad", [0, -1, D("0"), D("-5"), D("NaN"), 25])
def test_una_banda_exige_porcentajes_positivos_y_finitos_en_decimal(bad):
    with pytest.raises(ValueError, match="band percentages"):
        ProcurementBandConfig(fair_pct=bad)


@pytest.mark.parametrize("bad", [0, -1, D("0"), D("-5"), D("NaN"), 50])
def test_la_banda_critica_valida_su_porcentaje_igual_que_la_normal(bad):
    with pytest.raises(ValueError, match="band percentages"):
        ProcurementBandConfig(critical_fair_pct=bad)


def test_una_banda_exige_dias_minimos_enteros_y_no_negativos():
    for bad in (-1, 3.0, "3", True):
        with pytest.raises(ValueError, match="min_days"):
            ProcurementBandConfig(min_days=bad)


def test_un_hito_sin_titulo_se_rechaza():
    with pytest.raises(ValueError, match="title"):
        _milestone(title="   ")


def test_un_hito_exige_un_plazo_entero_y_no_negativo():
    for bad in (-1, 2.5, "10"):
        with pytest.raises(ValueError, match="lead_time_days"):
            _milestone(lead_time_days=bad)


def test_un_hito_con_plazo_valido_se_acepta():
    assert _milestone(lead_time_days=0).lead_time_days == 0


def test_una_actividad_aprobada_sin_clave_o_sin_localizador_se_rechaza():
    for overrides in ({"activity_key": "  "}, {"locator": " "}):
        with pytest.raises(ValueError, match="exact key and locator"):
            _activity(**overrides)


def test_un_plazo_negativo_o_de_otro_tipo_se_rechaza():
    for bad in (-1, 40.0, "40"):
        with pytest.raises(ValueError, match="nonnegative integer in calendar days"):
            ProcurementDuration(bad, TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plazo:1"))


def test_una_confirmacion_sin_zona_horaria_se_rechaza():
    scope = TimingScope(UUID(int=1), UUID(int=2), UUID(int=3))
    activity = ApprovedActivity(
        scope.tenant_id, scope.project_id, UUID(int=4), UUID(int=5), UUID(int=6), UUID(int=7),
        "ACT-1", "row:1", date(2027, 3, 2),
    )
    with pytest.raises(ValueError, match="timezone"):
        persisted_purchase_anchors(
            scope=scope,
            required_on_site=date(2027, 3, 1),
            timing_confirmed_at=datetime(2026, 12, 28, 3, 0),
            timing_confirmed_by=EDITOR,
            verified_current_activity=activity,
        )
