"""El presupuesto de coste aprobado se puede cargar y no entra en la comparación.

PROVISIONAL: aceptar `cost_baseline` en la ruta de selección es la decisión pendiente de
producto. Lo que se fija aquí es el contrato mínimo: la ruta lo acepta y lo guarda, la
comparación contratado/previsión sigue teniendo exactamente dos lados, y la lectura del
resumen no se inventa un tercero.
"""

import importlib
import typing

from src.budget_forecast import repository as budget_repository
from src.budget_forecast import router as budget_router
from src.budget_forecast.summary import BudgetRole, BudgetSelectionRole


def _literal_values(alias: typing.Any) -> tuple[str, ...]:
    return typing.get_args(alias)


def test_la_ruta_de_seleccion_acepta_el_presupuesto_de_coste_aprobado() -> None:
    assert _literal_values(BudgetSelectionRole) == ("contracted", "forecast", "cost_baseline")


def test_la_comparacion_del_presupuesto_sigue_teniendo_dos_lados() -> None:
    assert _literal_values(BudgetRole) == ("contracted", "forecast")
    assert "cost_baseline" not in _literal_values(BudgetRole)


def test_la_ruta_usa_el_rol_de_seleccion_y_no_el_de_la_comparacion() -> None:
    module = importlib.reload(budget_router)
    hints = typing.get_type_hints(module.select_project_budget_forecast_source)
    assert hints["role"] is BudgetSelectionRole


def test_el_repositorio_guarda_el_rol_nuevo_y_lo_deja_fuera_del_resumen() -> None:
    module = importlib.reload(budget_repository)
    replace = module.BudgetForecastRepository.replace
    assert typing.get_type_hints(replace)["role"] is BudgetSelectionRole
    source = importlib.import_module(module.__name__).__file__
    assert source is not None
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    # La lectura del resumen descarta el rol nuevo en vez de colarlo como un tercer lado.
    assert 'if row["role"] not in ("contracted", "forecast"):' in text
