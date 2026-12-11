"""OCR boxes: real scanned PDF, WP4 offsets, stale/ambiguous fail-closed."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.documents.domain.ocr_geometry import (
    OCR_BOXES_KEY,
    build_geometry,
    page_ranges,
    quote_boxes,
    words_from_tesseract,
)


def _lineage(source: str, page_text: str) -> dict:
    return {
        "revision_id": str(uuid4()), "blob_hash": "a" * 64, "status": "OBSERVED_ONLY",
        "parsed_text_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "spans": [{"block_index": 0, "page": 1, "start_offset": 0,
                   "end_offset": len(page_text), "method": "OCR", "page_verified": True}],
    }


def _quote(source: str, start: int, end: int) -> dict:
    return {
        "text": source[start:end], "status": "VERIFIED_EXACT", "ambiguous": False,
        "original_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "original_spans": [{"page": 1, "start": start, "end": end}],
    }


def test_alignment_preserves_newlines_and_refuses_mismatch():
    data = {"text": ["", "PAYMENT", "DUE"], "left": [0, 10, 40], "top": [0, 20, 20],
            "width": [0, 20, 15], "height": [0, 10, 10]}
    source = "PAYMENT\n\nDUE"
    rows = words_from_tesseract(source, data, 100, 100)
    assert [(r["start"], r["end"]) for r in rows] == [(0, 7), (9, 12)]
    assert words_from_tesseract("PAYMENT NOW", data, 100, 100) == []
    geometry = build_geometry(_lineage(source, source), source, {0: rows})
    assert geometry is not None
    ranges = {1: (0, len(source))}
    quote = _quote(source, 0, len(source))
    boxes = quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=ranges)
    assert len(boxes) == 2
    assert boxes[0] == {"page": 1, "x0": 0.1, "y0": 0.2, "x1": pytest.approx(0.3),
                        "y1": pytest.approx(0.3)}
    assert quote_boxes({**quote, "ambiguous": True}, parsed_text=source, geometry=geometry, ranges=ranges) == []
    assert quote_boxes({**quote, "status": "NOT_VERIFIED"}, parsed_text=source, geometry=geometry, ranges=ranges) == []
    assert quote_boxes({**quote, "original_sha256": "bad"}, parsed_text=source, geometry=geometry, ranges=ranges) == []
    geometry["pages"]["1"].pop()
    assert quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=ranges) == []


def test_page_partition_matches_wp4():
    source = "FIRST\n\nSECOND"
    physical_map = {"spans": [{"page": 1, "start_offset": 0, "end_offset": 5},
                              {"page": 3, "start_offset": 7, "end_offset": 13}]}
    assert page_ranges(source, physical_map) == {1: (0, 7), 3: (7, 13)}


@pytest.mark.asyncio
async def test_real_scanned_pdf_ingestion_and_ocr_only_backfill(tmp_path, monkeypatch):
    fitz = pytest.importorskip("fitz")
    pytesseract = pytest.importorskip("pytesseract")
    try:
        pytesseract.get_tesseract_version()
    except Exception:
        pytest.skip("Tesseract system binary unavailable")
    if "eng" not in pytesseract.get_languages():
        pytest.skip("Tesseract English data unavailable")
    from scripts.backfill_ocr_quote_boxes import recalculate

    from src.core.ai.review.verification import QuoteInput, verify_finding
    from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser
    from src.documents.application.page_span_lineage import (
        read_a9_physical_page_map,
        record_revision_page_spans,
    )

    monkeypatch.delenv("C2PRO_N4_ENGINE", raising=False)
    # Rasterize a native PDF page and embed only its bitmap in a new PDF.
    # No invisible text layer; known positions are independent of OCR output.
    source_pdf = fitz.open()
    page = source_pdf.new_page(width=600, height=800)
    page.insert_text((60, 200), "PAYMENT DUE IN 30 DAYS", fontsize=24)
    page.insert_text((60, 300), "OTHER TERMS APPLY", fontsize=24)
    pix = page.get_pixmap(matrix=fitz.Matrix(3, 3))
    pdf = fitz.open()
    scan = pdf.new_page(width=600, height=800)
    scan.insert_image(scan.rect, stream=pix.tobytes("png"))
    assert not scan.get_text().strip()
    pdf_bytes = pdf.tobytes()
    pdf.close()
    source_pdf.close()
    path = tmp_path / "scanned.pdf"
    path.write_bytes(pdf_bytes)

    blocks = await PDFFileParser(ocr_language="eng").extract_text_and_offsets(path)
    assert len(blocks) == 1 and blocks[0]["ocr"] is True
    assert blocks[0]["ocr_word_boxes"]
    source = blocks[0]["text"].strip()
    assert "PAYMENT DUE IN 30 DAYS" in source
    revision = uuid4()
    blob_hash = hashlib.sha256(pdf_bytes).hexdigest()
    metadata = {"parsed_text": source, "parsed_text_revision_id": str(revision)}
    payload = {"file_format": ".pdf", "text_blocks": list(blocks), "document_coverage": {
        "origin": "pdf_file_parser", "source_inventory": {"inspection_available": True, "source_pages": 1},
        "page_analysis": list(blocks.page_diagnostics),
    }}
    record_revision_page_spans(metadata, parsed_payload=payload, parsed_text=source,
                               revision_id=revision, blob_hash=blob_hash)
    geometry = metadata[OCR_BOXES_KEY][str(revision)]
    physical = read_a9_physical_page_map(
        metadata, parsed_text=source, revision=SimpleNamespace(revision_id=revision, blob_hash=blob_hash),
    )
    assert physical is not None
    literal = "PAYMENT DUE IN 30 DAYS"
    result = verify_finding([QuoteInput(literal, 1)], {1: source}, []).quotes[0]
    assert result.status == "VERIFIED_EXACT"
    assert result.spans and not result.ambiguous
    quote = {
        "text": literal, "status": result.status, "ambiguous": result.ambiguous,
        "actual_page": result.actual_page, "claimed_page": result.claimed_page,
        "original_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "original_spans": [{"page": s.page, "start": s.start, "end": s.end} for s in result.spans],
    }
    boxes = quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=page_ranges(source, physical))
    assert len(boxes) == 5
    assert 0.08 < boxes[0]["x0"] < 0.15 and 0.20 < boxes[0]["y0"] < 0.26
    assert all(0 <= b["x0"] < b["x1"] <= 1 and 0 <= b["y0"] < b["y1"] <= 1 for b in boxes)
    # Existing C1-like metadata: no new OCR text and no model invocation.
    old = {k: v for k, v in metadata.items() if k != OCR_BOXES_KEY}
    updated, aligned, total = recalculate(pdf_bytes, old, str(revision), blob_hash, "eng")
    assert (aligned, total) == (1, 1)
    assert {k: v for k, v in updated.items() if k != OCR_BOXES_KEY} == old
    assert updated[OCR_BOXES_KEY][str(revision)] == geometry
    with pytest.raises(ValueError, match="bytes do not match"):
        recalculate(pdf_bytes + b"x", old, str(revision), blob_hash, "eng")



def test_cross_page_verified_normalization_uses_only_wp4_spans():
    from src.core.ai.review.verification import QuoteInput, verify_finding

    first = "The warranty lasts"
    second = "thirty days."
    source = first + "\n\n" + second
    lineage = _lineage(source, first)
    lineage["spans"].append({
        "block_index": 1, "page": 2, "start_offset": len(first) + 2,
        "end_offset": len(source), "method": "OCR", "page_verified": True,
    })
    def word_rows(text):
        tokens = text.split()
        n = len(tokens)
        return words_from_tesseract(text, {
            "text": tokens, "left": [10 + i * 20 for i in range(n)], "top": [20] * n,
            "width": [15] * n, "height": [10] * n,
        }, 100, 100)

    geometry = build_geometry(lineage, source, {0: word_rows(first), 1: word_rows(second)})
    assert geometry is not None
    literal = first + " " + second
    result = verify_finding([QuoteInput(literal, 1)], {1: first + "\n\n", 2: second}, []).quotes[0]
    assert result.status == "VERIFIED_NORMALIZED"
    quote = {
        "text": literal, "status": result.status, "ambiguous": result.ambiguous,
        "original_sha256": lineage["parsed_text_sha256"],
        "original_spans": [{"page": s.page, "start": s.start, "end": s.end} for s in result.spans],
    }
    ranges = {1: (0, len(first) + 2), 2: (len(first) + 2, len(source))}
    boxes = quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=ranges)
    assert [box["page"] for box in boxes] == [1, 1, 1, 2, 2]
    geometry["pages"].pop("2")
    assert quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=ranges) == []


def test_alert_projection_checks_original_candidate_and_never_mutates_it():
    from copy import deepcopy

    from src.alerts.application.ocr_quote_projection import _attach
    from src.analysis.domain.selective_review import CANDIDATE, KEY, SCHEMA, quote_fields, risk_hash

    source = "PAYMENT DUE"
    rows = words_from_tesseract(source, {
        "text": ["PAYMENT", "DUE"], "left": [10, 40], "top": [20, 20],
        "width": [20, 15], "height": [10, 10],
    }, 100, 100)
    geometry = build_geometry(_lineage(source, source), source, {0: rows})
    assert geometry is not None
    citation = {**_quote(source, 0, len(source)), "actual_page": 1, "claimed_page": 1}
    risk = {"title": "Payment", "verification_citations": [citation]}
    candidate = SimpleNamespace(payload={"extracted_risks": [risk]})
    before = deepcopy(candidate.payload)
    stored = {KEY: {"schema": SCHEMA, "kind": CANDIDATE, "ordinal": 0, "finding_hash": risk_hash(risk)}}
    public = {"quotes": quote_fields(risk)}
    _attach(public, stored, candidate, source, geometry, {1: (0, len(source))})
    assert len(public["quotes"][0]["boxes"]) == 2
    assert candidate.payload == before
    stale = {"quotes": quote_fields(risk)}
    _attach(stale, {KEY: {**stored[KEY], "finding_hash": "wrong"}}, candidate,
            source, geometry, {1: (0, len(source))})
    assert "boxes" not in stale["quotes"][0]
    assert candidate.payload == before
