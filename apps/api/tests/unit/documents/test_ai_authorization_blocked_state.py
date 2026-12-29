"""Punto 3 del encargo de demo: sin autorización de IA el estado es "Bloqueado", nunca "Analizado".

El proyecto no manda documentos al proveedor externo hasta que un administrador del proyecto
autoriza la IA (tablas project_ai_admin_assignments / project_ai_customer_authorizations y el
registro append-only de eventos). Cuando la puerta corta el analisis, el documento se persistia
como fallo generico y el boton Reintentar volvia a fallar: reintentar no cambia el consentimiento.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from src.documents.application.dtos import DocumentLifecycleStatus, FailureCode
from src.documents.application.processing_failure import public_processing_failure
from src.documents.application.retry_policy import RetryContext, retry_policy_blocker
from src.documents.domain.models import DocumentStatus, DocumentType

BLOCKER = "DOCUMENT_AI_EGRESS_BLOCKED"


def _document() -> SimpleNamespace:
    return SimpleNamespace(
        upload_status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        document_type=DocumentType.CONTRACT,
        document_metadata={
            "analysis_blocker_code": BLOCKER,
            "analysis_last_attempt_incomplete": True,
        },
        filename="contrato.pdf",
        parsing_error=None,
        updated_at=datetime(2026, 12, 27, 17, 23, tzinfo=UTC),
        id=uuid4(),
    )


def test_the_blocked_state_names_the_missing_authorization_and_the_admin_action() -> None:
    failure = public_processing_failure(
        _document(), DocumentLifecycleStatus.FAILED_RETRYABLE, blocker_code=BLOCKER
    )

    assert failure is not None
    assert failure.code is FailureCode.AI_AUTHORIZATION_REQUIRED
    assert failure.message.startswith("Bloqueado: falta autorización de IA")
    assert "administrador" in failure.message
    assert failure.retryable is False


def test_retry_is_not_offered_while_the_project_lacks_ai_authorization() -> None:
    denial = retry_policy_blocker(_document())

    assert denial is not None
    assert denial.code is FailureCode.AI_AUTHORIZATION_REQUIRED


def test_a_document_with_a_completed_analysis_is_not_a_blocked_failure() -> None:
    # Un documento realmente analizado no proyecta fallo: la etiqueta "Analizado" solo vale con
    # analysis_id, que es lo que decide decide_document_status.
    assert (
        public_processing_failure(_document(), DocumentLifecycleStatus.ANALYZED) is None
    )


def test_the_missing_ai_spending_cap_is_its_own_blocked_state_without_retry() -> None:
    """Segunda puerta, distinta del consentimiento de egress: sin tope de gasto de IA aprobado el
    analisis no arranca (N4_BUDGET_NOT_CONFIGURED) y reintentar no lo cambia."""
    document = _document()
    document.document_metadata = {
        "analysis_blocker_code": "N4_BUDGET_NOT_CONFIGURED",
        "analysis_last_attempt_incomplete": True,
    }

    failure = public_processing_failure(
        document,
        DocumentLifecycleStatus.FAILED_RETRYABLE,
        blocker_code="N4_BUDGET_NOT_CONFIGURED",
    )

    assert failure is not None
    assert failure.code is FailureCode.N4_BUDGET_NOT_CONFIGURED
    assert failure.message.startswith("Bloqueado: falta configurar el tope de gasto de IA")
    assert "administrador" in failure.message
    assert failure.retryable is False
    denial = retry_policy_blocker(document)
    assert denial is not None and denial.code is FailureCode.N4_BUDGET_NOT_CONFIGURED


def test_a_retry_re_evaluates_the_gate_and_runs_when_consent_exists_now() -> None:
    """La marca guardada no es el consentimiento actual: con consentimiento vigente, el reintento
    avanza y el estado deja de ser Bloqueado (pasa a fallo reintentable)."""
    document = _document()

    assert retry_policy_blocker(document, consent_granted=True) is None

    failure = public_processing_failure(
        document,
        DocumentLifecycleStatus.FAILED_RETRYABLE,
        blocker_code=BLOCKER,
        context=RetryContext(ai_consent_granted=True),
    )

    assert failure is not None
    assert failure.code is not FailureCode.AI_AUTHORIZATION_REQUIRED
    assert failure.retryable is True


def test_a_retry_stays_blocked_when_the_consent_is_revoked() -> None:
    document = _document()

    denial = retry_policy_blocker(document, consent_granted=False)
    assert denial is not None and denial.code is FailureCode.AI_AUTHORIZATION_REQUIRED

    failure = public_processing_failure(
        document,
        DocumentLifecycleStatus.FAILED_RETRYABLE,
        blocker_code=BLOCKER,
        context=RetryContext(ai_consent_granted=False),
    )
    assert failure is not None
    assert failure.code is FailureCode.AI_AUTHORIZATION_REQUIRED
    assert failure.retryable is False
