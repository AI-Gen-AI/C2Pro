"""Punto 3 (a): lectura del consentimiento de IA por proyecto para la pantalla de administracion.

La pantalla no puede adivinar el estado: la API lo deriva de las decisiones append-only. Esta
prueba fija las cuatro situaciones que el administrador tiene que poder distinguir.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

_ROUTER = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "projects"
    / "adapters"
    / "http"
    / "project_ai_authorization_router.py"
)
_spec = importlib.util.spec_from_file_location("project_ai_authorization_router", _ROUTER)
assert _spec is not None and _spec.loader is not None
router_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(router_module)

effective_consent = router_module.effective_consent


def test_a_project_without_decisions_has_never_authorized() -> None:
    assert effective_consent(None, None, set()) == "never"


def test_the_last_revocation_wins_over_any_earlier_grant() -> None:
    assert effective_consent("revoke", None, {str(uuid4())}) == "revoked"


def test_a_grant_whose_authorization_is_still_valid_reads_granted() -> None:
    reference = uuid4()
    assert effective_consent("grant", reference, {str(reference)}) == "granted"


def test_a_grant_whose_authorization_expired_reads_expired_not_granted() -> None:
    assert effective_consent("grant", uuid4(), {str(uuid4())}) == "expired"


def test_a_grant_without_a_reference_never_reads_granted() -> None:
    assert effective_consent("grant", None, {str(uuid4())}) == "expired"


def test_the_view_model_keeps_identifiers_and_never_evidence_text() -> None:
    """El modelo de lectura solo lleva identificadores, etiquetas e instantes."""
    fields = set(router_module.ProjectAiAuthorizationView.model_fields)
    assert fields == {
        "project_id",
        "effective",
        "last_decision_kind",
        "last_decision_at",
        "last_decision_authorization_ref",
        "caller_is_project_ai_admin",
        "available_authorizations",
        "assigned_admins",
        "synthetic_declared",
        "synthetic_declared_at",
        "synthetic_declared_by",
    }


def test_a_declared_synthetic_project_without_customer_history_reads_as_synthetic() -> None:
    """La pantalla necesita saber que la marca exime hoy, no solo que existe."""
    reference = uuid4()

    assert effective_consent(None, None, set(), synthetic_exempt=True) == "synthetic"
    # Con historial de cliente la marca no exime: manda la última decisión (aquí, la revocación).
    assert effective_consent("revoke", reference, {str(reference)}) == "revoked"
