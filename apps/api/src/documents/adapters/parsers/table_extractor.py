"""Selective, loss-averse table extraction for the global review parser.

Only the extractor adapter depends on PyMuPDF's table API. The rest consumes
rectangles and cell strings, so another reader can implement TableExtractor.
Markdown is a parser representation, not a verbatim PDF quotation.
"""
from __future__ import annotations

import math
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Protocol, cast

import fitz

BBox = tuple[float, float, float, float]
PAGE_TABLE_BUDGET_SECONDS = 2.0
DOCUMENT_TABLE_BUDGET_SECONDS = 15.0
MAX_DRAWING_PATHS = 2_000


class TableBudgetExceeded(RuntimeError):
    """Optional table work ran out of time."""


class TableComplexityExceeded(RuntimeError):
    """A page exceeds the native vector complexity guard."""


def _positive_seconds(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def configured_table_budgets() -> tuple[float, float]:
    """Page and cumulative document seconds; invalid overrides use safe defaults."""
    return (
        _positive_seconds("C2PRO_TABLES_MAX_SECONDS_PAGE", PAGE_TABLE_BUDGET_SECONDS),
        _positive_seconds("C2PRO_TABLES_MAX_SECONDS", DOCUMENT_TABLE_BUDGET_SECONDS),
    )


def _check_deadline(deadline: float) -> None:
    if perf_counter() >= deadline:
        raise TableBudgetExceeded


@dataclass(frozen=True)
class ExtractedTable:
    bbox: BBox
    rows: tuple[tuple[str, ...], ...]

    def markdown(self) -> str:
        # Keep the first physical row, including blank cells; do not infer an
        # external header or synthesize column names. Multiline cell text is
        # flattened within the cell, never moved to another row.
        def cell(value: str) -> str:
            return " ".join(value.split()).replace("\\", "\\\\").replace("|", "\\|")

        lines = ["| " + " | ".join(cell(v) for v in row) + " |" for row in self.rows]
        lines.insert(1, "| " + " | ".join("---" for _ in self.rows[0]) + " |")
        return "\n".join(lines)


class TableExtractor(Protocol):
    """Page-local table detection and extraction, independent of the output renderer."""

    def extract(self, page: fitz.Page) -> Sequence[ExtractedTable]: ...


class PyMuPDFTableExtractor:
    """Use the already installed reader; no OCR, model, or extra dependency."""

    def extract(self, page: fitz.Page) -> Sequence[ExtractedTable]:
        # Default PyMuPDF lines strategy requires vector paths. Do not call
        # find_tables on pages that cannot contain such a table. Borderless
        # tables remain a known limitation, not an assurance of absence.
        paths = page.get_drawings()
        if not paths:
            return ()
        if len(paths) > MAX_DRAWING_PATHS:
            raise TableComplexityExceeded
        return tuple(
            ExtractedTable(
                bbox=tuple(table.bbox),
                rows=tuple(
                    tuple("" if value is None else value for value in row)
                    for row in table.extract()
                ),
            )
            for table in page.find_tables(paths=paths).tables
        )


class UnsafeTableReplacement(ValueError):
    """The candidate cannot safely replace native page text."""


def _valid_bbox(box: BBox) -> bool:
    return (
        len(box) == 4
        and all(math.isfinite(value) for value in box)
        and box[0] < box[2]
        and box[1] < box[3]
    )


def _overlap(a: BBox, b: BBox) -> bool:
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _nonspace(text: str) -> Counter[str]:
    return Counter(c for c in text if not c.isspace())


def _validate_tables(tables: Sequence[ExtractedTable]) -> None:
    for index, table in enumerate(tables):
        if (
            not _valid_bbox(table.bbox)
            or len(table.rows) < 2
            or len(table.rows[0]) < 2
            or any(len(row) != len(table.rows[0]) for row in table.rows)
            or not any(cell.strip() for row in table.rows for cell in row)
            or any(_overlap(table.bbox, other.bbox) for other in tables[:index])
        ):
            raise UnsafeTableReplacement("ambiguous table geometry or cells")


def _owner(box: BBox, tables: Sequence[ExtractedTable]) -> int | None:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    matches = [
        i for i, t in enumerate(tables)
        if t.bbox[0] <= x < t.bbox[2] and t.bbox[1] <= y < t.bbox[3]
    ]
    if len(matches) > 1:
        raise UnsafeTableReplacement("ambiguous character ownership")
    return matches[0] if matches else None


def _native_char_blocks(page: fitz.Page) -> list[list[tuple[str, BBox | None]]]:
    """Mirror PDFFileParser's dict/span flattening, with glyph geometry."""
    result: list[list[tuple[str, BBox | None]]] = []
    for block in page.get_text("rawdict").get("blocks", []):
        if block["type"] != 0:
            continue
        chars: list[tuple[str, BBox | None]] = []
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                chars.extend((char["c"], cast(BBox, tuple(char["bbox"])))
                             for char in span.get("chars", []))
            if not chars or not chars[-1][0].endswith(" "):
                chars.append((" ", None))
        if "".join(value for value, _ in chars).strip():
            result.append(chars)
    return result


def _replace_tables(
    page: fitz.Page,
    baseline: list[dict[str, Any]],
    tables: Sequence[ExtractedTable],
    *, deadline: float,
) -> list[dict[str, Any]]:
    """Replace only geometry-owned glyphs; keep other native text in order.

    If glyph extraction no longer agrees with the legacy parser, or table
    cells omit/duplicate any non-whitespace glyph, keep the entire page
    unchanged. A multiset check detects content loss, not semantic row
    correctness; the latter still needs the contract-page acceptance check.
    """
    _check_deadline(deadline)
    _validate_tables(tables)
    char_blocks = _native_char_blocks(page)
    if len(char_blocks) != len(baseline):
        raise UnsafeTableReplacement("legacy and glyph blocks differ")

    page_number = page.number + 1
    result: list[dict[str, Any]] = []
    emitted: set[int] = set()
    observed: list[Counter[str]] = [Counter() for _ in tables]

    for original, chars in zip(baseline, char_blocks, strict=True):
        _check_deadline(deadline)
        if "".join(value for value, _ in chars).strip() != original["text"]:
            raise UnsafeTableReplacement("legacy and glyph text differ")

        runs: list[tuple[int | None, list[tuple[str, BBox | None]]]] = []
        last_owner = None
        for char_index, (value, box) in enumerate(chars):
            if char_index % 256 == 0:
                _check_deadline(deadline)
            owner = last_owner if box is None else _owner(box, tables)
            last_owner = owner
            if owner is not None:
                observed[owner].update(_nonspace(value))
            if not runs or runs[-1][0] != owner:
                runs.append((owner, []))
            runs[-1][1].append((value, box))

        if all(owner is None for owner, _ in runs):
            result.append(original)
            continue

        for owner, run in runs:
            text = "".join(value for value, _ in run).strip()
            if not text:
                continue
            if owner is not None:
                if owner not in emitted:
                    table = tables[owner]
                    result.append({
                        "text": table.markdown(),
                        "bbox": table.bbox,
                        "page": page_number,
                        "kind": "table",
                        "source_format": "markdown",
                    })
                    emitted.add(owner)
                continue
            boxes = [box for _, box in run if box is not None]
            if not boxes:
                raise UnsafeTableReplacement("outside text lacks geometry")
            result.append({
                "text": text,
                "bbox": (
                    min(box[0] for box in boxes),
                    min(box[1] for box in boxes),
                    max(box[2] for box in boxes),
                    max(box[3] for box in boxes),
                ),
                "page": page_number,
            })

    for index, table in enumerate(tables):
        expected = _nonspace("".join(cell for row in table.rows for cell in row))
        if index not in emitted or observed[index] != expected:
            raise UnsafeTableReplacement("table cells do not cover owned glyphs")
    return result


def extract_page_tables(
    page: fitz.Page,
    baseline: list[dict[str, Any]],
    extractor: TableExtractor,
    *, document_deadline: float | None = None,
    page_budget_seconds: float = PAGE_TABLE_BUDGET_SECONDS,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return original blocks on uncertain extraction; diagnostics contain no text."""
    started = perf_counter()
    deadline = started + page_budget_seconds
    if document_deadline is not None:
        deadline = min(deadline, document_deadline)
    detected: int | None = None
    status = "DETECTION_OR_EXTRACTION_ERROR"
    output = baseline
    extracted = 0
    try:
        _check_deadline(deadline)
        tables = tuple(extractor.extract(page))
        detected = len(tables)
        # PyMuPDF's synchronous native operations cannot be preempted here.
        # Never publish a late result or continue optional work past budget.
        _check_deadline(deadline)
        if not tables:
            status = "NO_TABLES"
        else:
            candidate = _replace_tables(page, baseline, tables, deadline=deadline)
            _check_deadline(deadline)
            output = candidate
            extracted = detected
            status = "EXTRACTED"
    except TableBudgetExceeded:
        status = "FALLBACK_TIME_BUDGET"
    except TableComplexityExceeded:
        status = "FALLBACK_COMPLEXITY_BUDGET"
    except UnsafeTableReplacement:
        status = "FALLBACK_UNSAFE"
    except Exception:
        # Optional enhancement must not break legacy parsing or log document
        # content (including exception strings). Explicit diagnostics expose it.
        status = "DETECTION_OR_EXTRACTION_ERROR"

    return output, {
        "status": status,
        "detected_tables": detected,
        "extracted_tables": extracted,
        "elapsed_ms": round((perf_counter() - started) * 1000, 3),
    }


def summarize_table_timeouts(page_diagnostics: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Count confirmed table-page timeouts separately from undetected pages.

    A deadline can expire before find_tables. Unknown pages must be compared
    with a private, independently observed table-page inventory in C1;
    they must never be reported as pages without tables.
    """
    confirmed: list[int] = []
    unknown: list[int] = []
    for row in page_diagnostics:
        info = row.get("tables")
        if not isinstance(info, dict) or info.get("status") != "FALLBACK_TIME_BUDGET":
            continue
        detected = info.get("detected_tables")
        if detected is None:
            unknown.append(row["page"])
        elif detected > 0:
            confirmed.append(row["page"])
    return {
        "confirmed_table_pages_skipped_by_time": len(confirmed),
        "confirmed_table_page_numbers": confirmed,
        "unknown_table_presence_pages_skipped_by_time": len(unknown),
        "unknown_table_presence_page_numbers": unknown,
    }
