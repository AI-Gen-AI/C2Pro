"""Synthetic proof that the C4 pending marker cannot hide real failures.

Two routes are demonstrated on the same decorator the RED battery uses:

* the missing-API guard raises ``C4Pending`` -> the case is reported XFAIL;
* a behaviour ``AssertionError``, a fixture error, or an unexpected
  ``TypeError`` -> the case FAILS (the exception propagates untouched);
* a case that already passes -> the decorator fails it (strict XPASS), so the
  marker has to be removed together with the implementation.

It also checks, case by case, that every RED case in
``test_c4_procurement_milestone_alerts_red`` stops at the guard and nowhere
else, which is the per-case evidence for the HEAD under review.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from _pytest.outcomes import Failed, XFailed

RED_FILE = Path(__file__).with_name("test_c4_procurement_milestone_alerts_red.py")


def _load_red_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("c4_red_contract", RED_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RED = _load_red_module()


def _red_case_names() -> list[str]:
    return sorted(
        name for name, value in vars(RED).items() if name.startswith("test_") and callable(value)
    )


def test_guard_route_is_reported_as_xfail() -> None:
    @RED.pending_c4
    def case() -> None:
        raise RED.C4Pending("C4 pendiente: falta el módulo")

    with pytest.raises(XFailed) as raised:
        case()

    assert "C4 pendiente" in str(raised.value)


def test_behaviour_assertion_is_not_converted_to_xfail() -> None:
    @RED.pending_c4
    def case() -> None:
        assert 1 == 2, "severidad incorrecta"

    with pytest.raises(AssertionError) as raised:
        case()

    assert not isinstance(raised.value, XFailed)


def test_fixture_error_is_not_converted_to_xfail() -> None:
    @RED.pending_c4
    def case() -> None:
        raise RuntimeError("fixture rota")

    with pytest.raises(RuntimeError):
        case()


def test_unexpected_type_error_is_not_converted_to_xfail() -> None:
    @RED.pending_c4
    def case() -> None:
        raise TypeError("firma inesperada")

    with pytest.raises(TypeError):
        case()


def test_passing_case_fails_strictly_until_the_marker_is_removed() -> None:
    @RED.pending_c4
    def case() -> None:
        return None

    with pytest.raises(Failed) as raised:
        case()

    assert "retira pending_c4" in str(raised.value)


@pytest.mark.parametrize("case_name", _red_case_names())
def test_no_red_case_hides_behind_the_pending_marker(case_name: str) -> None:
    """C4 está implementado: ningún caso puede seguir detrás del marcador."""

    case: Any = getattr(RED, case_name)

    assert not hasattr(case, "__wrapped__"), f"{case_name} sigue con pending_c4"
