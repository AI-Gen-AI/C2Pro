"""Project private processing diagnostics into an allowlisted buyer-facing failure."""

from datetime import UTC, datetime
from typing import Protocol

from src.core.json_types import JsonDict
from src.core.tasks.time_limits import PROCESSING_TIME_LIMIT_CODE, PROCESSING_TIME_LIMIT_MESSAGE_ES
from src.documents.application.dtos import DocumentLifecycleStatus, FailureCode, ProcessingFailure
from src.documents.application.retry_policy import (
    RetryContext,
    RetryDocument,
    retry_denial,
    structured_budget_format,
)


class DocumentDiagnostics(RetryDocument, Protocol):
    @property
    def parsing_error(self) -> str | None: ...

    @property
    def updated_at(self) -> datetime | None: ...


BLOCKER_MESSAGES = {
    FailureCode.AI_AUTHORIZATION_REQUIRED: (
        "Bloqueado: falta autorización de IA. Este proyecto no envía documentos al proveedor de IA "
        "hasta que un administrador del proyecto lo autorice, así que no se ha analizado nada. "
        "Pide a un administrador que active la autorización de IA del proyecto."
    ),
    FailureCode.N4_BUDGET_NOT_CONFIGURED: (
        "Bloqueado: falta configurar el tope de gasto de IA del proyecto. Sin tope aprobado no se "
        "analiza nada, y reintentar no lo cambia. Un administrador del proyecto tiene que fijarlo "
        "antes de volver a analizar."
    ),
    FailureCode.N4_BUDGET_EXCEEDED: "Se ha alcanzado el tope de gasto de IA del proyecto. Un administrador del proyecto tiene que ampliarlo antes de volver a analizar.",
    FailureCode.N4_PARTIAL_RESULTS: "El análisis dejó resultados parciales sin aprobar. Revisa los hallazgos disponibles antes de continuar.",
    FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED: "Hay que comprobar una ejecución anterior antes de repetir el análisis. Contacta con la persona responsable del proyecto.",
}

STRUCTURED_SOURCE_FORMAT_MESSAGES = {
    ".pdf": (
        "El presupuesto tiene que estar en Excel (.xlsx). Este archivo es PDF y C2Pro no puede "
        "extraer las partidas, así que no hay nada que comparar con el contrato. Convierte el "
        "presupuesto a Excel y súbelo como nueva versión; si no tienes el Excel, pídelo a quien "
        "emitió la oferta."
    ),
    ".docx": (
        "El presupuesto tiene que estar en Excel (.xlsx). Este archivo es Word y C2Pro no puede "
        "extraer las partidas, así que no hay nada que comparar con el contrato. Convierte el "
        "presupuesto a Excel y súbelo como nueva versión; si no tienes el Excel, pídelo a quien "
        "emitió la oferta."
    ),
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

def _is_ai_authorization_blocker(blocker_code: object) -> bool:
    return blocker_code in (
        "DOCUMENT_AI_EGRESS_BLOCKED",
        FailureCode.AI_AUTHORIZATION_REQUIRED,
    )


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
    context: RetryContext = RetryContext(),
) -> ProcessingFailure | None:
    if not is_processing_failure(lifecycle):
        return None
    metadata = document.document_metadata or {}
    # A budget in a format that cannot yield structured rows has a specific, actionable reason.
    # Retrying the same file can never work, so the retry is not offered.
    unsupported_format = structured_budget_format(document)
    if unsupported_format is not None:
        failed_at = context.failed_at or document.updated_at
        if failed_at is not None:
            failed_at = (
                failed_at.replace(tzinfo=UTC)
                if failed_at.tzinfo is None
                else failed_at.astimezone(UTC)
            )
        return ProcessingFailure(
            code=FailureCode.STRUCTURED_SOURCE_FORMAT,
            message=STRUCTURED_SOURCE_FORMAT_MESSAGES[unsupported_format],
            retryable=False,
            failed_at=failed_at,
        )
    recovery = metadata.get("processing_recovery")
    recovery_reason = (
        recovery.get("reason")
        if isinstance(recovery, dict) and recovery.get("outcome") == "fail_retryable"
        else None
    )
    # The stored blocker is evidence of the last attempt, not of the project's current consent. If
    # consent exists now, the document is no longer blocked: it is a failure that can be retried, and
    # the next attempt replaces the marker with its own result. Without this, the buyer would keep
    # reading "Bloqueado" while the retry already works.
    if _is_ai_authorization_blocker(blocker_code) and context.ai_consent_granted is True:
        blocker_code = None
    denial = retry_denial(document, lifecycle, context, blocker_code=blocker_code)
    retryable = denial is None
    if denial is not None:
        code = denial.code
    else:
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
