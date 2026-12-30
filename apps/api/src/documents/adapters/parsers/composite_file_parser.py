"""
Composite File Parser Adapter (TS-UD-DOC-XLS-001).

This adapter implements the IFileParserService port, delegating parsing
to specific parsers based on document type and format.
"""

import asyncio
from pathlib import Path
from typing import Any

from src.budget_forecast.source import BudgetSourceError, extract_xlsx_budget
from src.documents.adapters.parsers.bc3_file_parser import BC3FileParser, BC3ParsingError
from src.documents.adapters.parsers.docx_file_parser import DocxFileParser, DocxParsingError
from src.documents.adapters.parsers.excel_file_parser import (
    ExcelFileParser,
    ExcelParsingError,
    ForecastBudgetUpload,
)
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser, PDFParsingError
from src.documents.adapters.parsers.source_inventory import (
    inspect_docx_source_inventory,
    inspect_pdf_source_inventory,
)
from src.documents.domain.models import Document, DocumentType
from src.documents.domain.source_language import observe_source_language
from src.documents.ports.file_parser_service import IFileParserService


class CompositeFileParser(IFileParserService):
    def __init__(
        self,
        bc3_parser: BC3FileParser,
        excel_parser: ExcelFileParser,
        pdf_parser: PDFFileParser,
        docx_parser: DocxFileParser | None = None,
    ):
        self.bc3_parser = bc3_parser
        self.excel_parser = excel_parser
        self.pdf_parser = pdf_parser
        self.docx_parser = docx_parser or DocxFileParser()

    @classmethod
    def create(cls) -> "CompositeFileParser":
        """
        Factory method to create a CompositeFileParser with default parser instances.

        Returns:
            CompositeFileParser with BC3, Excel, and PDF parsers initialized.
        """
        return cls(
            bc3_parser=BC3FileParser(),
            excel_parser=ExcelFileParser(),
            pdf_parser=PDFFileParser(),
            docx_parser=DocxFileParser(),
        )

    @staticmethod
    def _language_observation(document: Document, blocks: list[dict[str, Any]]) -> dict[str, str]:
        if getattr(document, "document_type", None) != DocumentType.CONTRACT:
            return {}
        return {
            "source_language": observe_source_language(
                text for block in blocks if isinstance(text := block.get("text"), str)
            ),
            "source_language_basis": "parser_text_en_es_heuristic",
        }

    async def parse_document_file(self, document: Document, file_path: Path) -> dict[str, Any]:
        """
        Parses a document file based on its type and format by delegating to specific parsers.
        """
        file_format = (document.file_format or "").lower()

        if file_format == ".pdf":
            try:
                text_blocks = await self.pdf_parser.extract_text_and_offsets(file_path)
                inventory = inspect_pdf_source_inventory(file_path, text_blocks)
                return {
                    "file_format": file_format,
                    # Drop the transient OCR sidecar before JSON persistence.
                    "text_blocks": list(text_blocks),
                    "document_coverage": {
                        "status": "UNVERIFIED",
                        "origin": "pdf_file_parser",
                        **self._language_observation(document, text_blocks),
                        "limitations": [
                            "text_extraction_not_verified_against_source",
                            *inventory["limitations"],
                        ],
                        "source_inventory": inventory,
                        # One diagnostic per physical page, including pages
                        # with no text. The parser sidecar contains no source
                        # content or OCR exception strings.
                        "page_analysis": list(getattr(text_blocks, "page_diagnostics", [])),
                    },
                }
            except PDFParsingError as e:
                raise ValueError(f"PDF parsing failed: {e}")

        if file_format == ".docx":
            if document.document_type in {DocumentType.BUDGET, DocumentType.SCHEDULE}:
                raise ValueError("budget/schedule require .xlsx/.bc3")
            try:
                text_blocks = await self.docx_parser.extract_text_and_offsets(file_path)
                inventory = inspect_docx_source_inventory(file_path, text_blocks)
                return {
                    "file_format": file_format,
                    "text_blocks": text_blocks,
                    "document_coverage": {
                        "status": "UNVERIFIED",
                        "origin": "docx_file_parser",
                        **self._language_observation(document, text_blocks),
                        "limitations": [
                            "text_extraction_not_verified_against_source",
                            *inventory["limitations"],
                        ],
                        "source_inventory": inventory,
                    },
                }
            except DocxParsingError as e:
                raise ValueError(f"DOCX parsing failed: {e}")

        if file_format in {".xlsx", ".xls"}:
            if document.document_type == DocumentType.SCHEDULE:
                try:
                    schedule = await self.excel_parser.parse_schedule(file_path)
                    return {
                        "file_format": file_format,
                        "schedule": schedule,
                        "document_coverage": getattr(schedule, "coverage", None) or await self.excel_parser.inspect_coverage(file_path),
                    }
                except ExcelParsingError as e:
                    raise ValueError(f"Excel schedule parsing failed: {e}")
            if document.document_type == DocumentType.BUDGET:
                try:
                    budget = await self.excel_parser.parse_budget(
                        file_path, route_forecast_upload=file_format == ".xlsx"
                    )
                    return {
                        "file_format": file_format,
                        "budget": budget,
                        "document_coverage": getattr(budget, "coverage", None) or await self.excel_parser.inspect_coverage(file_path),
                    }
                except ExcelParsingError as e:
                    # Explicit amount-only forecasts keep their stricter upload contract.
                    # The existing fallback also supports legacy forecast-only headers.
                    if file_format == ".xlsx" and (
                        isinstance(e, ForecastBudgetUpload)
                        or "Missing one or more required headers" in str(e)
                    ):
                        try:
                            source = await asyncio.to_thread(file_path.read_bytes)
                            extracted = await asyncio.to_thread(extract_xlsx_budget, source)
                            if not extracted.lines:
                                raise BudgetSourceError("no_usable_budget_lines")
                        except (BudgetSourceError, OSError):
                            pass  # Keep the original ingestion error if this is not an amount-only budget.
                        else:
                            return {
                                "file_format": file_format,
                                "budget": [
                                    {
                                        "item": row.item_code,
                                        "total": str(row.amount),
                                        "currency": row.currency,
                                    }
                                    for row in extracted.lines
                                ],
                                "document_coverage": {
                                    "status": "UNVERIFIED",
                                    "origin": "budget_forecast_amount_only_parser",
                                    "limitations": ["amount_only_no_quantity_or_unit_price"],
                                },
                            }
                    raise ValueError(f"Excel budget parsing failed: {e}")
            raise ValueError(
                f"Excel parsing for document type {document.document_type.value} is not supported."
            )

        if file_format == ".bc3":
            try:
                bc3_budget = await self.bc3_parser.parse(file_path)
                return {
                    "file_format": file_format,
                    "budget": bc3_budget,
                    "document_coverage": {
                        "status": "UNVERIFIED",
                        "origin": "bc3_file_parser",
                        "limitations": ["third_party_parser_coverage_not_verified"],
                    },
                }
            except BC3ParsingError as e:
                raise ValueError(f"BC3 parsing failed: {e}")

        raise ValueError(
            "No parser available for file format: "
            f"{file_format} and document type: {document.document_type.value}; "
            "document coverage: UNSUPPORTED"
        )
