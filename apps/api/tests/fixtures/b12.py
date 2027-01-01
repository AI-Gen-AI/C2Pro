"""Shared source files and the real parser entry point for the B12 checks."""

from pathlib import Path
from uuid import uuid4

from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from src.documents.domain.models import Document, DocumentStatus, DocumentType

B12_FIXTURES = Path(__file__).resolve().parents[4] / "evals/fixtures/b12"
LONG_EPC = B12_FIXTURES / "epc-en-10-pages.pdf"


async def parse_contract(path, parser=None):
    document = Document(
        uuid4(),
        uuid4(),
        uuid4(),
        DocumentType.CONTRACT,
        path.name,
        DocumentStatus.UPLOADED,
        file_format=path.suffix,
    )
    return await (parser or CompositeFileParser.create()).parse_document_file(document, path)


def source_text(payload):
    return "\n\n".join(block["text"] for block in payload["text_blocks"]).strip()
