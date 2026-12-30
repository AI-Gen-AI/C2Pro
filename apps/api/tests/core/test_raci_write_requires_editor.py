"""A3: escribir en la RACI es editar el proyecto; un lector recibe 403."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.core.auth.models import UserRole
from src.stakeholders.adapters.http.raci_router import require_raci_editor, router


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
def test_un_lector_no_puede_escribir_en_la_raci(role):
    actor = SimpleNamespace(role=role, is_active=True)
    with pytest.raises(HTTPException) as error:
        require_raci_editor(actor)
    assert error.value.status_code == 403


def test_un_usuario_inactivo_tampoco_aunque_sea_editor():
    actor = SimpleNamespace(role=UserRole.USER, is_active=False)
    with pytest.raises(HTTPException) as error:
        require_raci_editor(actor)
    assert error.value.status_code == 403


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
def test_un_editor_pasa(role):
    require_raci_editor(SimpleNamespace(role=role, is_active=True))


def test_el_endpoint_de_escritura_declara_la_comprobacion():
    # La comprobación tiene que estar cableada en la ruta, no sólo existir.
    writes = [route for route in router.routes if getattr(route, "path", "") == "/assignments"]
    assert writes, "no se encontró la ruta de asignaciones"
    assert any(
        dependency.dependency is require_raci_editor for dependency in writes[0].dependencies
    )
