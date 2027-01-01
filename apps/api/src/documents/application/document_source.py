"""Resolve and fetch the immutable bytes a document operation must read (P0b).

The worker, the synchronous parse path and downloads all read a revision object by its
exact ``DocumentRevision.blob_key`` and verify its SHA-256 before use. A task that pins a
revision keeps reading that revision even after a newer one becomes current. Only a
document with no revision lineage at all falls back to its legacy ``{id}{ext}`` object.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypedDict
from uuid import UUID

from src.core.ai.document_egress_policy import CORPUS, is_corpus_revision
from src.documents.domain.models import Document
from src.documents.domain.storage_keys import legacy_document_object_key
from src.documents.ports.file_parser_service import IFileParserService
from src.documents.ports.storage_service import IStorageService
from src.temporal.domain.document_revision import DocumentRevision
from src.temporal.ports.document_revision_repository import IDocumentRevisionRepository

REVISION_NOT_FOUND = "revision not found or access denied"
REVISION_HASH_MISMATCH = "immutable revision blob hash mismatch"


class RevisionSourceError(ValueError):
    """The requested revision cannot be read safely; never fall back to another object."""


async def resolve_source_revision(
    *,
    revision_repository: IDocumentRevisionRepository,
    document_id: UUID,
    tenant_id: UUID,
    revision_id: UUID | None,
) -> DocumentRevision | None:
    """Return the pinned revision, else the current one, inside the tenant and document.

    ``None`` means the document has no revision lineage (legacy upload).
    """
    if revision_id is not None:
        revision = await revision_repository.get_by_id(revision_id, tenant_id)
        if revision is None or revision.document_id != document_id or revision.tenant_id != tenant_id:
            raise RevisionSourceError(REVISION_NOT_FOUND)
        return revision
    return await revision_repository.get_current(document_id, tenant_id)


def verify_revision_file_hash(file_path: Path, expected_hash: str) -> None:
    """Fail closed if fetched bytes are not the revision they claim to be."""
    digest = hashlib.sha256()
    with file_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected_hash:
        raise RevisionSourceError(REVISION_HASH_MISMATCH)


def read_verified_revision_file(file_path: Path, expected_hash: str) -> bytes:
    """Read and hash ONE byte snapshot, never returning unverified file content.

    Call this from a worker thread. Consumers must parse the returned bytes
    rather than reopening the mutable source path after verification.
    """
    source_bytes = file_path.read_bytes()
    if hashlib.sha256(source_bytes).hexdigest() != expected_hash:
        raise RevisionSourceError(REVISION_HASH_MISMATCH)
    return source_bytes


async def fetch_source_file(
    *,
    storage: IStorageService,
    document: Document,
    revision: DocumentRevision | None,
) -> Path:
    """Download the immutable object for ``revision`` (or the legacy object if none)."""
    if revision is None:
        return await storage.download_file(legacy_document_object_key(document.id, document.filename))
    file_path = await storage.download_object(revision.blob_key)
    try:
        verify_revision_file_hash(file_path, revision.blob_hash)
    except BaseException:
        # A failed verification must not leave an owned copy behind.
        if getattr(storage, "download_object_is_temporary", False) is True:
            with suppress(OSError):
                file_path.unlink(missing_ok=True)
        raise
    return file_path


def _copy_verified_snapshot(source: Path, target: Path, expected_hash: str) -> None:
    digest = hashlib.sha256()
    with source.open("rb") as input_file, target.open("xb") as output_file:
        for chunk in iter(lambda: input_file.read(1024 * 1024), b""):
            digest.update(chunk)
            output_file.write(chunk)
    if digest.hexdigest() != expected_hash:
        raise RevisionSourceError(REVISION_HASH_MISMATCH)


async def parse_rag_source(
    *, parser: IFileParserService, document: Document, file_path: Path,
    revision: DocumentRevision | None,
) -> tuple[dict[str, Any], bool]:
    """For the corpus exception, parse only the exact checked bytes in a private copy."""
    if revision is None or not is_corpus_revision(
        blob_hash=revision.blob_hash, operator_json=os.getenv(CORPUS),
    ):
        return await parser.parse_document_file(document, file_path), False

    with TemporaryDirectory(prefix="c2pro-rag-verified-") as directory:
        snapshot = Path(directory) / ("source" + Path(file_path).suffix)
        await asyncio.to_thread(_copy_verified_snapshot, Path(file_path), snapshot, revision.blob_hash)
        return await parser.parse_document_file(document, snapshot), True


class _RagSourceProof(TypedDict, total=False):
    verified_blob_sha: str
    parsed_from_verified_corpus: bool


def rag_source_proof(revision: DocumentRevision | None, corpus_snapshot: bool) -> _RagSourceProof:
    proof: _RagSourceProof = {}
    if revision is not None:
        proof["verified_blob_sha"] = revision.blob_hash
        if corpus_snapshot:
            proof["parsed_from_verified_corpus"] = True
    return proof


__all__ = [
    "REVISION_HASH_MISMATCH",
    "REVISION_NOT_FOUND",
    "RevisionSourceError",
    "fetch_source_file",
    "parse_rag_source",
    "rag_source_proof",
    "read_verified_revision_file",
    "resolve_source_revision",
    "verify_revision_file_hash",
]
