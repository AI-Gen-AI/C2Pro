"""
Use Case for parsing a document, extracting entities, and ingesting for RAG.
"""
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

import structlog
from fastapi import HTTPException, status

from src.core.json_types import JsonDict
from src.core.tenants.types import require_tenant_id
from src.documents.application.budget_stated_total import record_revision_stated_total
from src.documents.application.document_coverage import (
    record_revision_document_coverage,
    record_revision_parsed_text_digest,
)
from src.documents.application.document_source import (
    fetch_source_file,
    parse_rag_source,
    rag_source_proof,
    resolve_source_revision,
)
from src.documents.application.page_span_lineage import record_revision_page_spans
from src.documents.domain.models import DocumentStatus, DocumentType
from src.documents.domain.upload_policy import (
    WBS_ANALYSIS_EXCLUDED_DETAIL,
    is_analysis_excluded,
    is_health_schedule_csv,
)
from src.documents.ports.document_repository import IDocumentRepository
from src.documents.ports.entity_extraction_service import IEntityExtractionService
from src.documents.ports.file_parser_service import IFileParserService
from src.documents.ports.rag_ingestion_service import IRagIngestionService
from src.documents.ports.storage_service import IStorageService
from src.temporal.ports.document_revision_repository import IDocumentRevisionRepository

logger = structlog.get_logger()


def _extract_parsed_text(parsed_payload: JsonDict) -> str:
    """Extract readable text from parsed payload for analysis fallback.

    Mirrors the priority chain from _extract_rag_text in the RAG ingestion
    service, adding budget handling that was previously missing.
    """
    # Priority 1: PDF text blocks
    text_blocks = cast(list[JsonDict], parsed_payload.get("text_blocks", []))
    if text_blocks:
        return "\n\n".join(
            cast(str, block.get("text", ""))
            for block in text_blocks
            if isinstance(block.get("text"), str)
        ).strip()

    # Priority 2: Legacy/extracted clauses
    clauses = cast(list[JsonDict], parsed_payload.get("clauses", []))
    if clauses:
        parts: list[str] = []
        for clause in clauses:
            if not isinstance(clause, dict):
                continue
            title = clause.get("title", "")
            content = clause.get("content", clause.get("text", ""))
            if title and content:
                parts.append(f"{title}: {content}")
            elif content:
                parts.append(str(content))
        if parts:
            return "\n\n".join(parts).strip()

    # Priority 3: Schedule rows
    schedule_rows = cast(list[JsonDict], parsed_payload.get("schedule", []))
    if schedule_rows:
        lines: list[str] = []
        for row in schedule_rows:
            if not isinstance(row, dict):
                continue
            desc = row.get("description", row.get("activity", row.get("task", "")))
            start = row.get("start_date", row.get("start", ""))
            end = row.get("end_date", row.get("end", ""))
            parts_row = [str(desc)]
            if start:
                parts_row.append(f"start: {start}")
            if end:
                parts_row.append(f"end: {end}")
            lines.append(" | ".join(parts_row))
        if lines:
            return "\n".join(lines).strip()

    # Priority 4: Budget chapters (Excel BUDGET / BC3)
    budget = parsed_payload.get("budget", {})
    if isinstance(budget, dict):
        budget_parts: list[str] = []
        header = budget.get("header", {})
        if isinstance(header, dict) and "project_name" in header:
            budget_parts.append(f"Project: {header['project_name']}")
        chapters = cast(list[JsonDict], budget.get("chapters", []))
        for ch in chapters:
            if not isinstance(ch, dict):
                continue
            code = ch.get("code", ch.get("chapter_code", ""))
            description = ch.get("description", ch.get("name", ""))
            amount = ch.get("amount", ch.get("total", ""))
            line = f"  {code} {description}"
            if amount:
                line += f" — {amount}"
            budget_parts.append(line)
        if len(budget_parts) > 1:
            return "\n".join(budget_parts).strip()

    # Priority 5: Generic raw text keys
    for key in ("full_text", "text", "raw_text", "content"):
        value = parsed_payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    return ""


def _extract_budget_stated_total(parsed_payload: JsonDict) -> float | int | None:
    """TS-COH-BUD-RECON-004: extract budget declared total from parser payload."""
    budget = parsed_payload.get("budget")
    stated_total = getattr(budget, "stated_total", None)
    if isinstance(stated_total, int | float) and not isinstance(stated_total, bool):
        return stated_total
    if isinstance(budget, dict):
        dict_total = budget.get("stated_total")
        if isinstance(dict_total, int | float) and not isinstance(dict_total, bool):
            return dict_total
    return None


def _extract_budget_stated_total_locator(parsed_payload: JsonDict) -> str | None:
    """S4: the ``Sheet!row`` the parser observed the declared total at, or None."""
    locator = getattr(parsed_payload.get("budget"), "stated_total_locator", None)
    return locator if isinstance(locator, str) and locator else None


def _extract_budget_currencies(parsed_payload: JsonDict) -> list[str]:
    """Denominations the budget source states, so its total keeps its currency."""
    currencies = getattr(parsed_payload.get("budget"), "currencies", None)
    if not isinstance(currencies, set | frozenset | list | tuple):
        return []
    return sorted({c for c in currencies if isinstance(c, str) and c})


class ParseDocumentUseCase:
    def __init__(
        self,
        document_repository: IDocumentRepository,
        storage_service: IStorageService,
        file_parser_service: IFileParserService,
        entity_extraction_service: IEntityExtractionService,
        rag_ingestion_service: IRagIngestionService,
        revision_repository: IDocumentRevisionRepository | None = None,
    ):
        self.document_repository = document_repository
        self.storage_service = storage_service
        self.file_parser_service = file_parser_service
        self.entity_extraction_service = entity_extraction_service
        self.rag_ingestion_service = rag_ingestion_service
        self.revision_repository = revision_repository

    async def execute(self, tenant_id: UUID, document_id: UUID, user_id: UUID) -> None:  # noqa: ARG002 — user_id reserved for future audit/permissions
        scoped_tenant_id = require_tenant_id(tenant_id)
        # 1. Get document and ensure it exists
        document = await self.document_repository.get_by_id(scoped_tenant_id, document_id)
        if not document:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found or access denied.")
        if is_health_schedule_csv(document.document_type, getattr(document, "filename", None)):
            raise HTTPException(status_code=409, detail="Schedule CSV uses the version review flow.")
        if is_analysis_excluded(document.document_type):
            # PC-2b.3: a WBS source is parsed only by the deterministic WBS importer.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=WBS_ANALYSIS_EXCLUDED_DETAIL)

        # 2. Mark document as PARSING
        await self.document_repository.update_status(
            scoped_tenant_id, document_id, DocumentStatus.PARSING
        )
        await self.document_repository.commit()

        try:
            # 3. Download the immutable bytes of the current revision (P0b); a document
            # without revision lineage falls back to its legacy object.
            revision = (
                await resolve_source_revision(
                    revision_repository=self.revision_repository,
                    document_id=document.id,
                    tenant_id=scoped_tenant_id,
                    revision_id=None,
                )
                if self.revision_repository is not None
                else None
            )
            file_path = await fetch_source_file(
                storage=self.storage_service, document=document, revision=revision
            )

            # 4. Parse the document file
            parsed_payload, corpus_snapshot = await parse_rag_source(
                parser=self.file_parser_service, document=document, file_path=file_path, revision=revision,
            )

            # 5. Extract entities (Stakeholders, WBS, BOM)
            await self.entity_extraction_service.extract_entities_from_document(
                document=document,
                parsed_payload=parsed_payload,
                tenant_id=scoped_tenant_id,
            )

            # 6. Ingest for RAG
            await self.rag_ingestion_service.ingest_document_chunks(
                document=document,
                parsed_payload=parsed_payload,
                tenant_id=scoped_tenant_id,
                # Lane C / C3a: stamped with the revision just parsed, so this
                # replaces only that revision's chunks and readers can scope them.
                revision_id=revision.revision_id if revision is not None else None,
                **rag_source_proof(revision, corpus_snapshot),
            )

            # 7. Extract parsed_text and store in document_metadata
            # This enables the analysis endpoint to find and use the document text.
            parsed_text = _extract_parsed_text(parsed_payload)
            metadata = dict(document.document_metadata or {})
            record_revision_document_coverage(
                metadata,
                parsed_payload=parsed_payload,
                revision_id=revision.revision_id if revision is not None else None,
                blob_hash=revision.blob_hash if revision is not None else None,
            )
            record_revision_page_spans(
                metadata, parsed_payload=parsed_payload,
                parsed_text=parsed_text,
                revision_id=revision.revision_id if revision is not None else None,
                blob_hash=revision.blob_hash if revision is not None else None,
            )
            if parsed_text:
                metadata["parsed_text"] = parsed_text
                record_revision_parsed_text_digest(
                    metadata,
                    parsed_text=parsed_text,
                    revision_id=revision.revision_id if revision is not None else None,
                )
                if revision is not None:
                    metadata["parsed_text_revision_id"] = str(revision.revision_id)
                else:
                    metadata.pop("parsed_text_revision_id", None)
            if document.document_type == DocumentType.BUDGET:
                stated_total = _extract_budget_stated_total(parsed_payload)
                record_revision_stated_total(
                    metadata,
                    revision_id=revision.revision_id if revision is not None else None,
                    blob_hash=revision.blob_hash if revision is not None else None,
                    total=stated_total,
                    currencies=(
                        _extract_budget_currencies(parsed_payload)
                        if stated_total is not None
                        else None
                    ),
                    source_locator=_extract_budget_stated_total_locator(parsed_payload),
                )
            await self.document_repository.update_metadata(
                scoped_tenant_id, document_id, metadata
            )

            # 8. Update document status to PARSED
            await self.document_repository.update_status(
                scoped_tenant_id,
                document_id,
                DocumentStatus.PARSED,
                parsing_error=None,
                parsed_at=datetime.now(UTC),
            )

            await self.document_repository.commit()

        except Exception as e:
            logger.error("document_parsing_failed", document_id=document_id, error=str(e))
            await self.document_repository.update_status(
                scoped_tenant_id, document_id, DocumentStatus.ERROR, parsing_error=str(e)
            )
            await self.document_repository.commit()
            raise # Re-raise to ensure error is propagated
