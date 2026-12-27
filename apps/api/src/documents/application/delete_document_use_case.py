"""
Use Case for deleting a document and its stored revision objects (P0b).

The database delete goes first: append-only history (``project_events`` referencing the
document's revisions) may refuse it, and then no byte may be removed. Only after the delete
is committed are the document's own objects removed — its document-scoped revision prefix
and any legacy ``{id}{ext}`` object. Keys are document-scoped, so this never touches another
document's or tenant's bytes. A storage failure at that point leaves unreferenced objects
behind (logged for cleanup) instead of a live document without bytes.
"""
from uuid import UUID

import structlog
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError

from src.core.tenants.types import require_tenant_id
from src.documents.application.get_document_use_case import GetDocumentUseCase  # Reuse use case
from src.documents.domain.storage_keys import document_object_prefix, legacy_document_object_key
from src.documents.ports.document_repository import IDocumentRepository
from src.documents.ports.storage_service import IStorageService

logger = structlog.get_logger()

WBS_IMPORT_SOURCE_FK = "fk_wbs_import_sources_revision"

# Rows that legitimately outlive the document: they block the delete on purpose, and every one of
# them is a 409 the user can understand. Before this list existed, any of them escaped as an
# unhandled IntegrityError, so the buyer saw "Request failed with status code 500".
_PROVENANCE_BLOCK_MESSAGES: tuple[tuple[str, str], ...] = (
    (
        WBS_IMPORT_SOURCE_FK,
        "Este documento es la fuente de una importación de WBS: es historia de procedencia y no se puede borrar.",
    ),
    (
        "fk_n4_runs_revision",
        "Este documento tiene un registro de análisis de IA que se conserva como evidencia y no se puede borrar.",
    ),
    (
        "fk_hitl_finding_decisions_revision",
        "Este documento tiene decisiones de revisión humana registradas y no se puede borrar.",
    ),
    (
        "extracted_from_document_id",
        "Hay interesados extraídos de este documento: no se puede borrar mientras lo referencien.",
    ),
    (
        "fk_clauses_revision_identity",
        "Hay cláusulas vinculadas a una revisión de este documento y no se puede borrar.",
    ),
)
_DELETE_BLOCKED_DETAIL = (
    "El documento tiene registros asociados que impiden borrarlo. "
    "Contacta con la persona responsable del proyecto."
)


FOREIGN_KEY_VIOLATION = "23503"


def _sqlstate(exc: IntegrityError) -> str:
    """The PostgreSQL SQLSTATE of the driver error, or an empty string when it is not exposed."""
    orig = getattr(exc, "orig", None)
    for attribute in ("sqlstate", "pgcode"):
        value = getattr(orig, attribute, None)
        if isinstance(value, str) and value:
            return value
    return ""


def _integrity_constraint(exc: IntegrityError) -> str:
    """The known provenance constraint named by the database error, or an empty string."""
    message = str(getattr(exc, "orig", exc))
    for constraint, _detail in _PROVENANCE_BLOCK_MESSAGES:
        if constraint in message:
            return constraint
    return ""


def _delete_blocked_detail(constraint: str) -> str:
    for known, detail in _PROVENANCE_BLOCK_MESSAGES:
        if known == constraint:
            return detail
    return _DELETE_BLOCKED_DETAIL


class DeleteDocumentUseCase:
    def __init__(
        self,
        document_repository: IDocumentRepository,
        storage_service: IStorageService,
        get_document_use_case: GetDocumentUseCase,
    ):
        self.document_repository = document_repository
        self.storage_service = storage_service
        self.get_document_use_case = get_document_use_case

    async def execute(self, document_id: UUID, user_id: UUID, tenant_id: UUID) -> None:
        """
        Deletes a document record, then the objects that only that document owned.
        """
        scoped_tenant_id = require_tenant_id(tenant_id)
        document = await self.get_document_use_case.execute(document_id, user_id, scoped_tenant_id)

        try:
            await self.document_repository.delete(scoped_tenant_id, document_id)
            await self.document_repository.commit()
        except IntegrityError as exc:
            # PC-2b.3: a WBS source parsed into an import is provenance history (the import, and any
            # IMPORT_REVIEW change set built from it, must never lose its source). Nothing is removed.
            # The same holds for the N4 ledger, human review decisions, extracted stakeholders and
            # revision-bound clauses: the delete is refused, never an unhandled 500. The constraint
            # is logged so the next occurrence is diagnosable without the server traceback.
            sqlstate = _sqlstate(exc)
            if sqlstate != FOREIGN_KEY_VIOLATION:
                # Only a foreign-key refusal is a legitimate "this document is referenced". Any other
                # integrity error is a defect and must keep failing loudly.
                raise
            constraint = _integrity_constraint(exc)
            # Never the whole exception: the constraint name and the SQLSTATE are enough to diagnose
            # it, and the driver message can carry row values.
            logger.warning(
                "document_delete_blocked_by_integrity",
                document_id=str(document_id),
                constraint=constraint or "unrecognized",
                sqlstate=sqlstate,
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=_delete_blocked_detail(constraint),
            ) from exc

        prefix = document_object_prefix(scoped_tenant_id, document.project_id, document.id)
        try:
            await self.storage_service.delete_prefix(prefix)
        except Exception as exc:
            logger.warning(
                "document_revision_objects_not_deleted",
                document_id=str(document.id),
                prefix=prefix,
                error=str(exc),
            )

        legacy_key = legacy_document_object_key(document.id, document.filename)
        try:
            await self.storage_service.delete_file(legacy_key)
        except Exception as exc:
            logger.warning(
                "document_legacy_object_not_deleted",
                document_id=str(document.id),
                key=legacy_key,
                error=str(exc),
            )
