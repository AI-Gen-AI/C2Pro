"""Project private processing diagnostics into an allowlisted buyer-facing failure."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from src.core.json_types import JsonDict
from src.core.tasks.time_limits import PROCESSING_TIME_LIMIT_CODE, PROCESSING_TIME_LIMIT_MESSAGE_ES
from src.documents.application.dtos import DocumentLifecycleStatus, FailureCode, ProcessingFailure


@dataclass(frozen=True)
class FailureContext:
    retry_guard: FailureCode | None = None
    failed_at: datetime | None = None


class DocumentDiagnostics(Protocol):
    @property
    def document_metadata(self) -> JsonDict: ...

    @property
    def parsing_error(self) -> str | None: ...

    @property
    def updated_at(self) -> datetime | None: ...


BLOCKER_MESSAGES = {
    FailureCode.N4_BUDGET_NOT_CONFIGURED: "No hay un límite de gasto de IA autorizado para el proyecto. Pide a la persona responsable que lo configure.",
    FailureCode.N4_BUDGET_EXCEEDED: "Se ha alcanzado el límite de gasto de IA del proyecto. Pide a la persona responsable que lo amplíe",
    FailureCode.N4_PARTIAL_RESULTS: "El análisis dejó resultados parciales sin aprobar. Revisa los hallazgos disponibles antes de continuar.",
    FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED: "Hay que comprobar una ejecución anterior antes de repetir el análisis. Contacta con la persona responsable del proyecto.",
}

_MESSAGES = {
    FailureCode.INGESTION_FAILED: "No se pudo leer el documento. Comprueba que el archivo se abre y vuelve a intentarlo.",
    FailureCode.ANALYSIS_FAILED: "No se pudo completar el análisis del documento. Puedes volver a intentarlo.",
    FailureCode.PROCESSING_TIME_LIMIT: PROCESSING_TIME_LIMIT_MESSAGE_ES,
    FailureCode.RECOVERY_EXHAUSTED: "El procesamiento no terminó tras varios intentos. Puedes volver a intentarlo.",
    FailureCode.SETUP_REQUIRED: "El análisis necesita un ajuste de configuración. Contacta con la persona responsable del proyecto.",
    FailureCode.MANUAL_REVIEW_REQUIRED: "El procesamiento necesita una revisión manual. Contacta con la persona responsable del proyecto.",
    FailureCode.RETRY_UNAVAILABLE: "No se pudo completar el procesamiento. Contacta con la persona responsable del proyecto antes de intentarlo de nuevo.",
    **BLOCKER_MESSAGES,
}

_FAILED_STATES = frozenset(
    {DocumentLifecycleStatus.ERROR, DocumentLifecycleStatus.FAILED_RETRYABLE}
)


def is_processing_failure(lifecycle: DocumentLifecycleStatus) -> bool:
    return lifecycle in _FAILED_STATES


def is_known_analysis_timeout(metadata: JsonDict) -> bool:
    """Accept the stable code or the exact legacy safe literal, never raw diagnostics."""
    return (
        metadata.get("analysis_failure_code") == PROCESSING_TIME_LIMIT_CODE
        or metadata.get("analysis_failure_message") == PROCESSING_TIME_LIMIT_MESSAGE_ES
    )


def public_processing_failure(
    document: DocumentDiagnostics,
    lifecycle: DocumentLifecycleStatus,
    *,
    blocker_code: object = None,
    context: FailureContext = FailureContext(),
) -> ProcessingFailure | None:
    if not is_processing_failure(lifecycle):
        return None
    metadata = document.document_metadata or {}
    recovery = metadata.get("processing_recovery")
    recovery_reason = (
        recovery.get("reason")
        if isinstance(recovery, dict) and recovery.get("outcome") == "fail_retryable"
        else None
    )
    blocker = next((code for code in BLOCKER_MESSAGES if code == blocker_code), None)
    retryable = False
    if blocker:
        code = blocker
    elif (
        isinstance(metadata.get("n4_only_pilot"), dict)
        or recovery_reason == "n4_only_manual_review_required"
    ):
        code = FailureCode.MANUAL_REVIEW_REQUIRED
    elif recovery_reason == "configuration_required":
        code = FailureCode.SETUP_REQUIRED
    elif context.retry_guard is not None:
        code = context.retry_guard
    else:
        retryable = True
        if recovery_reason == "attempts_exhausted":
            code = FailureCode.RECOVERY_EXHAUSTED
        elif (
            lifecycle == DocumentLifecycleStatus.FAILED_RETRYABLE
            and is_known_analysis_timeout(metadata)
        ) or (
            lifecycle == DocumentLifecycleStatus.ERROR
            and document.parsing_error == PROCESSING_TIME_LIMIT_MESSAGE_ES
        ):
            code = FailureCode.PROCESSING_TIME_LIMIT
        elif lifecycle == DocumentLifecycleStatus.ERROR:
            code = FailureCode.INGESTION_FAILED
        else:
            code = FailureCode.ANALYSIS_FAILED

    # Legacy failures only have the persisted document-update time. Never use
    # upload time or request time to invent a failure timestamp.
    failed_at = context.failed_at or document.updated_at
    if failed_at is not None:
        failed_at = (
            failed_at.replace(tzinfo=UTC) if failed_at.tzinfo is None else failed_at.astimezone(UTC)
        )
    return ProcessingFailure(
        code=code, message=_MESSAGES[code], retryable=retryable, failed_at=failed_at
    )
