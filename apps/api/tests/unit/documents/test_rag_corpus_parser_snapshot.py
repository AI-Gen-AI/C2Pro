"""The synthetic RAG exemption follows the exact parser bytes, not a path or filename."""

import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core.ai.document_egress_policy import CORPUS
from src.documents.application.document_source import RevisionSourceError, parse_rag_source


@pytest.mark.asyncio
async def test_rag_corpus_uses_private_verified_snapshot_and_rejects_path_swap(tmp_path, monkeypatch):
    source = tmp_path / "fixture.pdf"
    fixture = b"fixture-only-document"
    digest = sha256(fixture).hexdigest()
    source.write_bytes(fixture)
    monkeypatch.setenv(CORPUS, json.dumps([digest]))
    revision = SimpleNamespace(blob_hash=digest)
    snapshot_path = None

    async def parse(document, path):
        nonlocal snapshot_path
        snapshot_path = path
        # Replacement of the mutable original after verification cannot affect the parser.
        source.write_bytes(b"different-unverified-document")
        assert path != source
        return {"text": path.read_bytes().decode()}

    parser = SimpleNamespace(parse_document_file=AsyncMock(side_effect=parse))
    payload, proved = await parse_rag_source(parser=parser, document=object(), file_path=source, revision=revision)
    assert proved and payload == {"text": fixture.decode()}
    assert snapshot_path is not None and not snapshot_path.exists()
    with pytest.raises(RevisionSourceError):
        await parse_rag_source(parser=parser, document=object(), file_path=source, revision=revision)
    parser.parse_document_file.assert_awaited_once()
