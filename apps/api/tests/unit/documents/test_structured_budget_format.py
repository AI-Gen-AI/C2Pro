"""Punto 4 del encargo de demo: un presupuesto en PDF no puede analizarse y hay que decirlo.

Antes, un presupuesto subido en PDF se aceptaba, no producia partidas y acababa en un fallo
generico ("No se pudo completar el analisis del documento. Puedes volver a intentarlo."), con
un boton Reintentar que solo podia volver a fallar. Ahora tiene su propio codigo, un mensaje
que nombra el formato admitido y la accion, y el reintento no se ofrece.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.documents.application.dtos import DocumentLifecycleStatus, FailureCode
from src.documents.application.processing_failure import public_processing_failure
from src.documents.application.retry_policy import retry_policy_blocker, structured_budget_format
from src.documents.domain.models import DocumentStatus, DocumentType


def _document(document_type: DocumentType, filename: str) -> SimpleNamespace:
    return SimpleNamespace(
        upload_status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        document_type=document_type,
        document_metadata={},
        filename=filename,
        parsing_error=None,
        updated_at=datetime(2026, 12, 27, 17, 43, tzinfo=UTC),
        id=uuid4(),
    )


def test_a_pdf_budget_names_the_format_it_needs() -> None:
    document = _document(DocumentType.BUDGET, "Lapola_Proposicion economica oferta_sellado.pdf")

    failure = public_processing_failure(
        document, DocumentLifecycleStatus.FAILED_RETRYABLE
    )

    assert failure is not None
    assert failure.code is FailureCode.STRUCTURED_SOURCE_FORMAT
    assert "Excel (.xlsx)" in failure.message
    assert "PDF" in failure.message
    assert "nueva versión" in failure.message
    assert failure.retryable is False
    assert failure.failed_at == document.updated_at


def test_a_word_budget_says_the_same_about_its_own_format() -> None:
    document = _document(DocumentType.BUDGET, "presupuesto.docx")

    failure = public_processing_failure(document, DocumentLifecycleStatus.FAILED_RETRYABLE)

    assert failure is not None and failure.code is FailureCode.STRUCTURED_SOURCE_FORMAT
    assert "Word" in failure.message


def test_an_excel_budget_keeps_the_generic_reason_and_its_retry() -> None:
    document = _document(DocumentType.BUDGET, "presupuesto.xlsx")

    failure = public_processing_failure(document, DocumentLifecycleStatus.FAILED_RETRYABLE)

    assert failure is not None
    assert failure.code is FailureCode.ANALYSIS_FAILED
    assert failure.retryable is True


def test_a_pdf_contract_is_not_a_budget_format_problem() -> None:
    document = _document(DocumentType.CONTRACT, "contrato.pdf")

    failure = public_processing_failure(document, DocumentLifecycleStatus.FAILED_RETRYABLE)

    assert failure is not None and failure.code is FailureCode.ANALYSIS_FAILED
    assert structured_budget_format(document) is None


@pytest.mark.parametrize("filename", ["presupuesto.pdf", "PRESUPUESTO.PDF", "presupuesto.docx"])
def test_retry_is_refused_for_a_budget_that_cannot_produce_rows(filename: str) -> None:
    document = _document(DocumentType.BUDGET, filename)

    denial = retry_policy_blocker(document)

    assert denial is not None
    assert denial.code is FailureCode.STRUCTURED_SOURCE_FORMAT


def test_retry_is_allowed_for_an_excel_budget() -> None:
    assert retry_policy_blocker(_document(DocumentType.BUDGET, "presupuesto.xlsx")) is None
