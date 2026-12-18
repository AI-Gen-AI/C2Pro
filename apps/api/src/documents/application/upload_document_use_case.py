"""
Use Case for uploading a document.
ADR-015: creates genesis DocumentRevision (rev_no=1) at initial upload.
Refers to Suite ID: TS-UA-DOC-UC-001.
"""

import hashlib
import os
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

import structlog
from fastapi import HTTPException, UploadFile, status

from src.analysis.application.n4_only_pilot_policy import (
    InitialClaimOwner,
    N4OnlyInitialAlreadyConsumed,
    N4OnlyInitialHold,
    N4OnlyInitialScope,
    N4OnlyPilotDenied,
    initial_marker,
)
from src.config import settings
from src.core.json_types import JsonDict
from src.core.tasks.snapshot_tasks import enqueue_project_snapshot
from src.core.tenants.types import TenantId, require_tenant_id
from src.documents.domain.models import Document, DocumentStatus, DocumentType
from src.documents.domain.storage_keys import revision_object_key
from src.documents.domain.upload_policy import (
    UploadFormatError,
    is_analysis_excluded,
    require_upload_extension,
)
from src.documents.ports.document_repository import IDocumentRepository
from src.documents.ports.storage_service import IStorageService
from src.projects.ports.project_repository import ProjectRepository
from src.temporal.domain.document_revision import DocumentRevision
from src.temporal.domain.project_snapshot import SnapshotTrigger
from src.temporal.domain.revision_event_factory import build_revision_ingested_event
from src.temporal.ports.document_revision_repository import IDocumentRevisionRepository
from src.temporal.ports.project_event_repository import IProjectEventRepository

logger = structlog.get_logger()

STRUCTURED_DOCUMENT_TYPES = {DocumentType.BUDGET, DocumentType.SCHEDULE}
STRUCTURED_DOCX_ERROR = "budget/schedule require .xlsx/.bc3"


def _now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class UploadDocumentUseCase:
    def __init__(
        self,
        document_repository: IDocumentRepository,
        storage_service: IStorageService,
        project_repository: ProjectRepository,
        revision_repository: IDocumentRevisionRepository | None = None,
        event_repository: IProjectEventRepository | None = None,
        initial_claim: InitialClaimOwner | None = None,
    ):
        self.document_repository = document_repository
        self.storage_service = storage_service
        self.project_repository = project_repository
        self.revision_repository = revision_repository
        self.event_repository = event_repository
        # Durable one-shot claim owner for N4-only INITIAL intakes (see n4_initial_claim.py). Absent => HOLD before
        # any effect. Never used by the normal upload.
        self.initial_claim = initial_claim
        # HTTP dispatch pins the worker to this revision after a successful execute. It is
        # reset per execution so a reused instance can never enqueue a stale revision.
        self.created_revision_id: UUID | None = None

        # Dependency invariant: a revision without its material ProjectEvent must
        # never be silently persisted. Legacy/test construction may omit BOTH, but
        # a revision_repository can never be wired without an event_repository.
        if revision_repository is not None and event_repository is None:
            raise ValueError(
                "event_repository is required when revision_repository is provided"
            )

    async def execute(
        self,
        project_id: UUID,
        file: UploadFile,
        document_type: DocumentType,
        user_id: UUID,
        tenant_id: UUID,
        metadata: JsonDict | None = None,
        n4_only_initial: N4OnlyInitialScope | None = None,
    ) -> Document:
        """Upload a document. ``n4_only_initial`` (server-provisioned, never client-supplied) selects the dedicated
        single-transaction INITIAL N4-only intake; without it this is exactly the normal upload."""
        if n4_only_initial is not None:
            return await self._execute_n4_only_initial(
                project_id, file, document_type, user_id, tenant_id, n4_only_initial
            )
        return await self._execute_normal(project_id, file, document_type, user_id, tenant_id, metadata)

    @staticmethod
    def _validate_file_request(file: UploadFile, document_type: DocumentType) -> tuple[str, int, str]:
        filename = cast(str, file.filename)
        file_size = getattr(file, "size", None)
        if not isinstance(file_size, int):
            current_position = file.file.tell()
            file.file.seek(0, 2)
            file_size = file.file.tell()
            file.file.seek(current_position)

        if file_size > settings.max_upload_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size exceeds limit of {settings.max_upload_size_mb}MB.",
            )

        file_extension = os.path.splitext(filename)[1].lower()
        if is_analysis_excluded(document_type):
            # PC-2b.3: a WBS source accepts its own formats only (never granted to other types).
            try:
                require_upload_extension(document_type, file_extension)
            except UploadFormatError as exc:
                raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        elif file_extension not in settings.allowed_document_types:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"File type {file_extension} is not allowed. "
                f"Allowed types: {', '.join(settings.allowed_document_types)}",
            )
        if file_extension == ".docx" and document_type in STRUCTURED_DOCUMENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=STRUCTURED_DOCX_ERROR,
            )
        return filename, file_size, file_extension

    async def _execute_normal(
        self,
        project_id: UUID,
        file: UploadFile,
        document_type: DocumentType,
        user_id: UUID,
        tenant_id: UUID,
        metadata: JsonDict | None,
    ) -> Document:
        self.created_revision_id = None
        if not metadata:
            metadata = {}

        scoped_tenant_id = require_tenant_id(tenant_id)
        filename, file_size, file_extension = self._validate_file_request(file, document_type)

        project_exists = await self.project_repository.exists_by_id(project_id, scoped_tenant_id)
        if not project_exists:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        new_document = Document(
            id=uuid4(),
            project_id=project_id,
            tenant_id=scoped_tenant_id,
            document_type=document_type,
            filename=filename,
            upload_status=DocumentStatus.QUEUED,
            parsed_at=None,
            parsing_error=None,
            created_by=user_id,
            file_format=file_extension,
            file_size_bytes=file_size,
        )

        await self.document_repository.add(scoped_tenant_id, new_document)
        await self.document_repository.commit()

        file.file.seek(0)
        content_bytes = await file.read()
        file.file.seek(0)
        file_hash = hashlib.sha256(content_bytes).hexdigest()

        # P0b: the bytes live only at the immutable revision object (the same key a
        # re-upload uses); storage_url is a pointer to it, never a mutable document path.
        blob_key = revision_object_key(
            tenant_id=scoped_tenant_id,
            project_id=project_id,
            document_id=new_document.id,
            blob_hash=file_hash,
            filename=filename,
        )
        if not await self.storage_service.file_exists(blob_key):
            await self.storage_service.upload_bytes(content_bytes, blob_key)

        await self.document_repository.update_storage_path(
            scoped_tenant_id, new_document.id, blob_key
        )
        await self.document_repository.update_status(
            scoped_tenant_id, new_document.id, DocumentStatus.UPLOADED
        )
        await self.document_repository.update_metadata(
            scoped_tenant_id, new_document.id, {"file_hash": file_hash}
        )
        await self.document_repository.commit()

        # H1: genesis revision at initial upload, content-addressed
        if self.revision_repository:
            assert self.event_repository is not None  # guaranteed by __init__ invariant
            now = _now_naive()
            genesis = DocumentRevision(
                revision_id=uuid4(),
                document_id=new_document.id,
                project_id=project_id,
                tenant_id=scoped_tenant_id,
                rev_no=1,
                parent_revision_id=None,
                blob_hash=file_hash,
                blob_key=blob_key,
                valid_from=now,
                created_at=now,
            )
            await self.revision_repository.append_revision(genesis)
            self.created_revision_id = genesis.revision_id

            event = build_revision_ingested_event(
                document_id=new_document.id,
                project_id=project_id,
                tenant_id=scoped_tenant_id,
                revision=genesis,
                filename=filename,
                actor=str(user_id),
            )
            await self.event_repository.append(event)

            # REVISION + PROJECT_EVENT commit atomically here, before the enqueue.
            await self.document_repository.commit()

            # Best-effort: enqueuing the snapshot task hits the Celery broker
            # synchronously. A broker/Redis outage must NOT fail the upload — the
            # document, its genesis revision, and its material event are already
            # persisted. (Mirrors the resilient _enqueue_document_processing in
            # the HTTP router.)
            try:
                enqueue_project_snapshot(
                    project_id=project_id,
                    tenant_id=scoped_tenant_id,
                    trigger=SnapshotTrigger.REVISION_INGESTED,
                    source_event_id=event.event_id,
                )
            except Exception as exc:  # pragma: no cover - infra failure path
                logger.warning(
                    "project_snapshot_enqueue_failed",
                    document_id=str(new_document.id),
                    project_id=str(project_id),
                    error=str(exc),
                )

        await self.document_repository.refresh(new_document)
        return new_document

    async def _execute_n4_only_initial(
        self,
        project_id: UUID,
        file: UploadFile,
        document_type: DocumentType,
        user_id: UUID,
        tenant_id: UUID,
        scope: N4OnlyInitialScope,
    ) -> Document:
        """INITIAL N4-only intake in ONE transaction: claim -> storage -> complete document -> genesis -> event -> ONE commit.

        There is deliberately no intermediate commit: the tenant context (``SET LOCAL``) and the transaction-scoped
        claim lock both live until the single final commit, which also makes the marker durable. The Document is built
        complete (status, storage URL, raw hash, marker) before the only ``add``: the repository's select-then-update
        helpers would silently skip a row that is not flushed yet. Nothing is dispatched or enqueued here.
        """
        self.created_revision_id = None
        _filename, file_size, file_extension = self._validate_file_request(file, document_type)
        filename = cast(str, file.filename)
        scoped_tenant_id = require_tenant_id(tenant_id)
        content = await self._authorize_n4_only_initial(
            scope, project_id=project_id, user_id=user_id, tenant_id=scoped_tenant_id,
            document_type=document_type, file_extension=file_extension, file=file,
        )
        if not await self.project_repository.exists_by_id(project_id, scoped_tenant_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        raw_sha256 = hashlib.sha256(content).hexdigest()
        document_id, revision_id = uuid4(), uuid4()
        blob_key = revision_object_key(
            tenant_id=scoped_tenant_id, project_id=project_id, document_id=document_id,
            blob_hash=raw_sha256, filename=filename,
        )
        if not await self.storage_service.file_exists(blob_key):
            await self.storage_service.upload_bytes(content, blob_key)  # content-addressed: an orphan on rollback is inert

        now = _now_naive()
        document = Document(
            id=document_id, project_id=project_id, tenant_id=scoped_tenant_id, document_type=document_type,
            filename=filename, upload_status=DocumentStatus.UPLOADED, parsed_at=None, parsing_error=None,
            created_by=user_id, file_format=file_extension, file_size_bytes=file_size, storage_url=blob_key,
            file_hash=raw_sha256,  # the REAL column, set from the verified bytes
            created_at=now, updated_at=now,
            document_metadata={
                "file_hash": raw_sha256,
                "n4_only_pilot": initial_marker(scope, document_id=document_id, revision_id=revision_id),
            },
        )
        genesis = DocumentRevision(
            revision_id=revision_id, document_id=document_id, project_id=project_id, tenant_id=scoped_tenant_id,
            rev_no=1, parent_revision_id=None, blob_hash=raw_sha256, blob_key=blob_key, valid_from=now, created_at=now,
        )
        if not (document.file_hash == genesis.blob_hash == raw_sha256 == scope.source_sha256):
            raise N4OnlyPilotDenied("N4-only initial raw hash is not coherent across document and revision")
        await self.document_repository.add(scoped_tenant_id, document)
        assert self.revision_repository is not None and self.event_repository is not None  # checked in authorize
        await self.revision_repository.append_revision(genesis)
        await self.event_repository.append(build_revision_ingested_event(
            document_id=document_id, project_id=project_id, tenant_id=scoped_tenant_id,
            revision=genesis, filename=filename, actor=str(user_id),
            n4_only_initial_scope_digest=scope.digest,  # retained consumption evidence in the SAME event
        ))
        await self.document_repository.commit()  # the ONLY commit: marker + genesis + event + claim become durable together
        self.created_revision_id = revision_id
        # No refresh and no other DB access after the commit: the tenant context (SET LOCAL) is gone by now and the
        # complete in-memory Document is already authoritative (timestamps included).
        return document

    async def _authorize_n4_only_initial(
        self,
        scope: N4OnlyInitialScope,
        *,
        project_id: UUID,
        user_id: UUID,
        tenant_id: TenantId,
        document_type: DocumentType,
        file_extension: str,
        file: UploadFile,
    ) -> bytes:
        """Deny BEFORE any write: actor, contract PDF, genesis owners, exact PDF hash, then the durable claim LAST.

        Returns the uploaded bytes whose sha256 was verified against the approved one.
        """
        scope.check_actor(tenant_id=tenant_id, project_id=project_id, user_id=user_id)
        if self.initial_claim is None:
            raise N4OnlyInitialHold("HOLD: no accredited durable atomic one-shot claim owner is wired")
        if document_type is not DocumentType.CONTRACT or file_extension != ".pdf":
            raise N4OnlyPilotDenied("N4-only initial intake accepts only the approved contract PDF")
        if self.revision_repository is None or self.event_repository is None:
            raise N4OnlyPilotDenied("N4-only initial intake requires the genesis revision owners")
        file.file.seek(0)
        content = await file.read()
        file.file.seek(0)
        scope.check_source(hashlib.sha256(content).hexdigest())
        try:
            claimed = await self.initial_claim.claim(
                tenant_id=tenant_id, project_id=project_id, scope_digest=scope.digest,
            )
        except N4OnlyInitialHold:
            raise
        except Exception as exc:  # the claim owner is unavailable: nothing may proceed
            raise N4OnlyInitialHold("HOLD: the durable one-shot claim owner is unavailable") from exc
        if claimed is not True:
            raise N4OnlyInitialAlreadyConsumed("N4-only initial scope already claimed")
        return content
