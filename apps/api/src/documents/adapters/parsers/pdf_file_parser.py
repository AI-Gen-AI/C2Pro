"""
PDF Parser Adapter.

Refers to Suite ID: TS-UAD-DOC-002.

This adapter provides functionality to extract text and its positional offsets from PDF documents
using PyMuPDF (Fitz), with OCR fallback for scanned documents using Tesseract.
"""

import asyncio
import io
import os
import threading
from pathlib import Path
from time import perf_counter
from typing import Any

import fitz  # PyMuPDF
import structlog

from src.documents.adapters.parsers.table_extractor import (
    PyMuPDFTableExtractor,
    TableExtractor,
    configured_table_budgets,
    extract_page_tables,
    summarize_table_timeouts,
)
from src.documents.domain.ocr_geometry import words_from_tesseract

logger = structlog.get_logger()

# PyMuPDF documents are not shared across threads; serialize PDF parsing in-process.
_PDF_PARSE_LOCK = threading.Lock()

# OCR imports - optional, will be None if not available. `pytesseract` and
# `Image` stay public module attributes: tests patch pdf_file_parser.Image.
pytesseract: Any = None
Image: Any = None
OCR_AVAILABLE = False

try:
    import pytesseract as _pytesseract_imported
    from PIL import Image as _PILImage_imported

    pytesseract = _pytesseract_imported
    Image = _PILImage_imported
    OCR_AVAILABLE = True
except ImportError:
    logger.warning("ocr_not_available", message="pytesseract/Pillow not installed, OCR disabled")


def _tesseract_binary_available() -> bool:
    """Probe whether the `tesseract` *system* binary is actually runnable.

    `pytesseract` is a thin wrapper around that binary — importing the
    Python package succeeding does not mean OCR will work. Without this
    probe, a missing binary is only discovered per-page, deep inside
    `_ocr_page`'s broad except-and-swallow, and scanned PDFs would silently
    yield empty text with no operator-visible signal of why. Extracted as
    its own function (rather than inline at import time) so it stays unit
    testable without reloading this module — reloading would rebind
    `PDFParsingError` to a new class object and break `except`/`isinstance`
    checks in modules that imported the pre-reload class (e.g.
    composite_file_parser.py).
    """
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception as exc:
        logger.warning(
            "ocr_tesseract_binary_missing",
            message=(
                "pytesseract is installed but the 'tesseract' system binary "
                "was not found (or failed to run). OCR is disabled — scanned "
                "PDFs will yield no text for image-only pages. Install the "
                "tesseract-ocr system package (see Dockerfile) to fix."
            ),
            error=str(exc),
        )
        return False


if OCR_AVAILABLE:
    OCR_AVAILABLE = _tesseract_binary_available()


# A scanned PDF can carry a NON-EMPTY but corrupt embedded text layer: a broken
# ToUnicode CMap yields U+FFFD replacement chars, and per-glyph positioning makes
# PyMuPDF emit mostly single-character tokens (e.g. "P a r t e s c o n t r a t").
# Such a layer must be re-OCR'd — otherwise every downstream step (clause
# extraction, coherence) runs on garbage. The previous code only OCR'd pages with
# NO text at all, so these corrupt-but-present layers slipped straight through.
_REPLACEMENT_CHAR = "�"


def _is_low_quality_text_layer(text: str) -> bool:
    """Heuristic: True when an extracted text layer looks corrupt and should be OCR'd."""
    stripped = text.strip()
    if len(stripped) < 40:
        # Too little to judge; the empty-page branch already handles the no-text case.
        return False
    if text.count(_REPLACEMENT_CHAR) / len(text) > 0.01:
        return True
    tokens = stripped.split()
    if not tokens:
        return True
    single_char_tokens = sum(1 for token in tokens if len(token) == 1)
    return single_char_tokens / len(tokens) > 0.5


class PDFParsingError(Exception):
    """Custom exception for PDF parsing errors."""

    pass


class PDFExtractionBlocks(list[dict[str, Any]]):
    """A list with transient per-page OCR diagnostics for the inventory.

    The composite adapter serializes ordinary list elements as extracted
    content; this diagnostic-only sidecar is emitted separately as metadata.
    No OCR exception text or source content enters the sidecar.
    """

    def __init__(self) -> None:
        super().__init__()
        self.ocr_diagnostics: list[dict[str, Any]] = []
        # Source-observed page statuses include pages with NO usable text.
        # Kept as sidecar: no raw provider errors or contractual prose.
        self.page_diagnostics: list[dict[str, Any]] = []


def _text_from_tsv(data: dict[str, Any]) -> str:
    """Reconstruct Tesseract reading order, retaining line/paragraph breaks.

    Word offsets are computed from this exact string, never from a second
    OCR invocation. Empty hierarchy rows do not contribute text.
    """
    parts: list[str] = []
    previous: tuple[int, ...] | None = None
    for i, raw in enumerate(data["text"]):
        word = str(raw).strip()
        if not word:
            continue
        group = tuple(int(data[k][i]) for k in ("block_num", "par_num", "line_num"))
        if previous is not None:
            if group[:2] != previous[:2]:
                parts.append("\n\n")
            elif group != previous:
                parts.append("\n")
            else:
                parts.append(" ")
        parts.append(word)
        previous = group
    return "".join(parts)


class PDFFileParser:
    """
    Adapter class for parsing PDF files.
    Encapsulates the logic specific to the PDF format and `PyMuPDF` library.
    Includes OCR fallback for scanned/image-based PDFs.
    """

    def __init__(self, ocr_language: str = "spa+eng", *,
                 table_extractor: TableExtractor | None = None,
                 ocr_timeout_seconds: float = 120):
        """
        Initialize PDF parser.

        Args:
            ocr_language: Tesseract language code(s) for OCR. Default is Spanish + English.
        """
        if not 0 < ocr_timeout_seconds < float("inf"):
            raise ValueError("OCR timeout must be finite and positive")
        self.ocr_timeout_seconds = ocr_timeout_seconds
        self.ocr_language = ocr_language
        self.table_extractor = table_extractor

    async def extract_text_and_offsets(self, pdf_path: Path) -> list[dict[str, Any]]:
        # Open, render and close the PyMuPDF document in the same worker thread.
        return await asyncio.to_thread(self._extract_serialized, pdf_path)

    def _extract_serialized(self, pdf_path: Path) -> list[dict[str, Any]]:
        with _PDF_PARSE_LOCK:
            return self._extract_text_and_offsets_sync(pdf_path)

    def _extract_text_and_offsets_sync(self, pdf_path: Path) -> list[dict[str, Any]]:
        """
        Extracts text blocks and their bounding box offsets from a PDF document.
        Falls back to OCR for pages with no extractable text.

        Args:
            pdf_path: The path to the PDF file.

        Returns:
            A list of dictionaries, where each dictionary represents a text block
            with its 'text' content and 'bbox' (bounding box) information.
            The bbox is a tuple (x0, y0, x1, y1).

        Raises:
            PDFParsingError: If the PDF file cannot be opened or processed.
        """
        if not pdf_path.exists():
            raise PDFParsingError(f"PDF file not found: {pdf_path}")
        if not pdf_path.suffix.lower() == ".pdf":
            raise PDFParsingError(f"File is not a PDF: {pdf_path}")

        text_blocks = PDFExtractionBlocks()
        ocr_pages = 0
        tables_enabled = os.getenv("C2PRO_N4_ENGINE") == "review_global_v1"
        extractor = (self.table_extractor or PyMuPDFTableExtractor()) if tables_enabled else None
        page_table_budget, table_seconds_remaining = configured_table_budgets() if tables_enabled else (0.0, 0.0)

        document = None
        try:
            document = fitz.open(pdf_path)
            total_pages = document.page_count

            for page_num in range(total_pages):
                page = document.load_page(page_num)
                page_text_blocks = self._extract_page_text_blocks(page, page_num)

                # Empty and corrupt native layers require OCR; additionally
                # inspect sparse native pages that contain images. Only sparse
                # OCR is additive: preserve original spans/offset provenance.
                page_text = " ".join(block["text"] for block in page_text_blocks)
                native_chars = len(page_text.strip())
                try:
                    has_images = bool(page.get_images(full=True))
                except Exception:
                    # Unknown page-image inventory cannot justify sparse OCR.
                    has_images = False
                if not page_text_blocks:
                    reason = "no_native_text"
                elif _is_low_quality_text_layer(page_text):
                    reason = "suspect_native_text"
                elif native_chars < 200 and has_images:
                    reason = "sparse_native_text"
                else:
                    reason = None
                status = "NATIVE_TEXT"
                ocr_chars = 0
                if reason is not None:
                    observation: dict[str, Any] = {
                        "page": page_num + 1, "reason": reason
                    }
                    if OCR_AVAILABLE:
                        ocr_text = self._ocr_page(
                            page, page_num, diagnostic=observation,
                        )
                        word_boxes = observation.pop("_word_boxes", [])
                        if ocr_text:
                            ocr_chars = len(ocr_text)
                            # Full-page bitmap is a render extent, NOT a
                            # word/line-level OCR bbox. Never label it as
                            # precise source geometry.
                            ocr_block = {
                                "text": ocr_text,
                                "bbox": (0, 0, page.rect.width, page.rect.height),
                                "page": page_num + 1,
                                "ocr": True,
                                **({"ocr_word_boxes": word_boxes} if word_boxes else {}),
                            }
                            if reason == "sparse_native_text":
                                if ocr_text.casefold() in page_text.casefold():
                                    status = "OCR_DUPLICATE_IGNORED"
                                else:
                                    page_text_blocks = [*page_text_blocks, ocr_block]
                                    status = "OCR_AUGMENTED"
                            elif reason == "suspect_native_text":
                                # The corrupt glyph layer cannot serve as
                                # evidence. Keep the reason in diagnostics.
                                page_text_blocks = [ocr_block]
                                status = "OCR_REPLACED_SUSPECT"
                            else:
                                page_text_blocks = [ocr_block]
                                status = "OCR_ONLY"
                            ocr_pages += 1
                            observation["outcome"] = "succeeded"
                        else:
                            observation.setdefault("outcome", "unclassified_no_text")
                    else:
                        observation["outcome"] = "unavailable"
                    if not ocr_chars:
                        outcome = observation["outcome"]
                        if reason == "sparse_native_text":
                            status = {
                                "failed": "SPARSE_OCR_FAILED",
                                "empty_result": "SPARSE_OCR_EMPTY",
                            }.get(outcome, "SPARSE_TEXT_UNVERIFIED")
                        elif reason == "suspect_native_text":
                            status = "SUSPECT_NATIVE_TEXT_UNVERIFIED"
                        else:
                            status = {
                                "failed": "OCR_FAILED",
                                "empty_result": "OCR_EMPTY_RESULT",
                                "unavailable": "OCR_UNAVAILABLE",
                            }.get(outcome, "OCR_UNCLASSIFIED")
                    text_blocks.ocr_diagnostics.append(observation)
                table_diagnostic = None
                if extractor is not None:
                    if status == "NATIVE_TEXT":
                        table_started = perf_counter()
                        page_text_blocks, table_diagnostic = extract_page_tables(
                            page, page_text_blocks, extractor,
                            document_deadline=table_started + table_seconds_remaining,
                            page_budget_seconds=page_table_budget,
                        )
                        table_seconds_remaining = max(
                            0.0, table_seconds_remaining - (perf_counter() - table_started),
                        )
                    else:
                        table_diagnostic = {"status": "SKIPPED_NON_NATIVE", "detected_tables": None,
                                            "extracted_tables": 0, "elapsed_ms": None}
                text_blocks.page_diagnostics.append({
                    "page": page_num + 1,
                    "status": status,
                    "reason": reason or "none",
                    "has_images": has_images,
                    "native_chars": native_chars,
                    "ocr_chars": ocr_chars,
                    **({"tables": table_diagnostic} if table_diagnostic is not None else {}),
                })

                text_blocks.extend(page_text_blocks)

            if tables_enabled:
                logger.info("pdf_table_timeouts", **summarize_table_timeouts(text_blocks.page_diagnostics))

            if ocr_pages > 0:
                logger.info(
                    "pdf_ocr_applied",
                    file=str(pdf_path.name),
                    total_pages=total_pages,
                    ocr_pages=ocr_pages,
                )

        except Exception as e:
            raise PDFParsingError(f"Failed to parse PDF {pdf_path}: {e}") from e
        finally:
            if document is not None:
                document.close()

        return text_blocks

    def _extract_page_text_blocks(self, page: fitz.Page, page_num: int) -> list[dict[str, Any]]:
        """Extract text blocks from a PDF page using PyMuPDF."""
        blocks = []
        data = page.get_text("dict")

        for block in data.get("blocks", []):
            if block["type"] == 0:  # Text block
                block_text = ""
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        block_text += span["text"]
                    block_text += " " if not block_text.endswith(" ") else ""

                if block_text.strip():
                    blocks.append(
                        {
                            "text": block_text.strip(),
                            "bbox": tuple(block["bbox"]),
                            "page": page_num + 1,
                        }
                    )

        return blocks

    def _ocr_page(
        self, page: fitz.Page, page_num: int,
        *, diagnostic: dict[str, Any] | None = None,
    ) -> str | None:
        """Apply OCR, exposing only an outcome code to the caller."""
        if not OCR_AVAILABLE or pytesseract is None or Image is None:
            if diagnostic is not None:
                diagnostic["outcome"] = "unavailable"
            return None

        try:
            # Render page to image at 200 DPI for good OCR quality
            mat = fitz.Matrix(200 / 72, 200 / 72)  # 200 DPI
            pix = page.get_pixmap(matrix=mat)

            # Convert to PIL Image
            img_data = pix.tobytes("png")
            image = Image.open(io.BytesIO(img_data))

            # One subprocess per page; text and boxes share the same source.
            data = pytesseract.image_to_data(
                image, lang=self.ocr_language, output_type=pytesseract.Output.DICT,
                timeout=self.ocr_timeout_seconds,
            )
            ocr_text = _text_from_tsv(data)
            if ocr_text:
                if diagnostic is not None:
                    diagnostic["outcome"] = "succeeded"
                    words = words_from_tesseract(ocr_text, data, image.width, image.height)
                    if words:
                        diagnostic["_word_boxes"] = words
                logger.debug("ocr_page_success", page=page_num + 1, chars=len(ocr_text))
                return ocr_text
            if diagnostic is not None:
                diagnostic["outcome"] = "empty_result"

        except Exception as e:
            if diagnostic is not None:
                diagnostic["outcome"] = "failed"
            logger.warning("ocr_page_failed", page=page_num + 1, error=str(e))

        return None
