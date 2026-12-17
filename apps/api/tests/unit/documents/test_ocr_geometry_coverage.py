"""Offline regression cases for OCR alignment, lineage and safe word geometry."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.documents.domain.ocr_geometry import (
    OCR_BOXES_KEY,
    build_geometry,
    page_ranges,
    quote_boxes,
    record_geometry,
    words_from_tesseract,
)

SOURCE = "FIRST PAYMENT DUE"
DATA = {
    "text": ["FIRST", "PAYMENT", "DUE"], "left": [10, 30, 60], "top": [20, 20, 20],
    "width": [15, 20, 15], "height": [10, 10, 10],
}


@pytest.fixture
def mapped():
    words = words_from_tesseract(SOURCE, DATA, 100, 100)
    lineage = {
        "revision_id": str(uuid4()), "blob_hash": "a" * 64, "status": "OBSERVED_ONLY",
        "parsed_text_sha256": sha256(SOURCE.encode()).hexdigest(),
        "spans": [{"page": 1, "start_offset": 0, "end_offset": len(SOURCE),
                   "block_index": 0, "method": "OCR", "page_verified": True}],
    }
    geometry = build_geometry(lineage, SOURCE, {0: words})
    assert geometry is not None
    quote = {
        "text": "PAYMENT", "status": "VERIFIED_EXACT", "ambiguous": False,
        "original_sha256": lineage["parsed_text_sha256"],
        "original_spans": [{"page": 1, "start": 6, "end": 13}],
    }
    return SimpleNamespace(words=words, lineage=lineage, geometry=geometry, quote=quote)


@pytest.mark.parametrize(("width", "height"), [(0, 100), (100, 0), (-1, 100)])
def test_invalid_raster_dimensions_are_not_evidence(width, height):
    assert words_from_tesseract(SOURCE, DATA, width, height) == []


@pytest.mark.parametrize("defect", ["missing_column", "short_column", "invalid_coordinate", "out_of_page", "zero_width"])
def test_tsv_bad_coordinates_fail_closed(defect):
    data = deepcopy(DATA)
    if defect == "missing_column":
        data.pop("top")
    elif defect == "short_column":
        data["width"].pop()
    elif defect == "invalid_coordinate":
        data["left"][0] = "invalid"
    elif defect == "out_of_page":
        data["left"][0] = 100
    else:
        data["width"][0] = 0
    assert words_from_tesseract(SOURCE, data, 100, 100) == []


@pytest.mark.parametrize("defect", ["status", "digest", "revision", "blob", "spans", "native", "unverified", "bounds", "index", "unaligned"])
def test_geometry_never_promotes_invalid_lineage(mapped, defect):
    lineage = deepcopy(mapped.lineage)
    words = deepcopy(mapped.words)
    if defect == "status":
        lineage["status"] = "TEXT_ALIGNMENT_UNVERIFIED"
    elif defect == "digest":
        lineage["parsed_text_sha256"] = "bad"
    elif defect == "revision":
        lineage["revision_id"] = None
    elif defect == "blob":
        lineage["blob_hash"] = None
    elif defect == "spans":
        lineage["spans"] = None
    elif defect == "native":
        lineage["spans"][0]["method"] = "NATIVE"
    elif defect == "unverified":
        lineage["spans"][0]["page_verified"] = False
    elif defect == "bounds":
        lineage["spans"][0]["end_offset"] = len(SOURCE) + 1
    elif defect == "index":
        lineage["spans"][0]["block_index"] = "0"
    elif defect == "unaligned":
        words[0]["text"] = "WRONG"
    assert build_geometry(lineage, SOURCE, {0: words}) is None


@pytest.mark.parametrize("defect", ["missing_x", "nan", "bool", "negative", "past_edge", "empty", "wrong_offset", "overlap"])
def test_invalid_word_rows_are_not_recorded(mapped, defect):
    words = deepcopy(mapped.words)
    if defect == "missing_x":
        words[0].pop("x")
    elif defect == "nan":
        words[0]["y"] = float("nan")
    elif defect == "bool":
        words[0]["width"] = True
    elif defect == "negative":
        words[0]["x"] = -0.1
    elif defect == "past_edge":
        words[0]["height"] = 2.0
    elif defect == "empty":
        words = []
    elif defect == "wrong_offset":
        words[0]["start"] = "0"
    elif defect == "overlap":
        words[1]["start"] = 0
    assert build_geometry(mapped.lineage, SOURCE, {0: words}) is None


def test_reingestion_replaces_only_exact_revision_geometry(mapped):
    rid = mapped.lineage["revision_id"]
    other = str(uuid4())
    metadata = {OCR_BOXES_KEY: {other: {"legacy": "preserve"}}}
    blocks = [{"text": SOURCE, "ocr": True, "ocr_word_boxes": mapped.words}]
    record_geometry(metadata, mapped.lineage, SOURCE, blocks)
    assert metadata[OCR_BOXES_KEY][rid] == mapped.geometry
    assert metadata[OCR_BOXES_KEY][other] == {"legacy": "preserve"}
    # A new extraction that cannot align must not revive stale geometry.
    record_geometry(metadata, mapped.lineage, SOURCE, [{"text": SOURCE, "ocr": True}])
    assert metadata[OCR_BOXES_KEY] == {other: {"legacy": "preserve"}}
    metadata = {OCR_BOXES_KEY: {rid: mapped.geometry}}
    record_geometry(metadata, mapped.lineage, SOURCE, [])
    assert OCR_BOXES_KEY not in metadata
    metadata = {OCR_BOXES_KEY: "malformed"}
    record_geometry(metadata, mapped.lineage, SOURCE, blocks)
    assert metadata[OCR_BOXES_KEY] == {rid: mapped.geometry}


@pytest.mark.parametrize("rows", [
    None, [], ["bad"], [{"page": "1", "start_offset": 0, "end_offset": 5}],
    [{"page": 1, "start_offset": -1, "end_offset": 5}],
    [{"page": 1, "start_offset": 0, "end_offset": 5}],
    [{"page": 1, "start_offset": 0, "end_offset": 5},
     {"page": 1, "start_offset": 6, "end_offset": len(SOURCE)}],
])
def test_invalid_physical_page_partition_is_not_used(rows):
    assert page_ranges(SOURCE, {"spans": rows}) == {}


def test_only_words_overlapping_verified_span_are_highlighted(mapped):
    boxes = quote_boxes(mapped.quote, parsed_text=SOURCE, geometry=mapped.geometry,
                        ranges={1: (0, len(SOURCE))})
    assert boxes == [{"page": 1, "x0": 0.3, "y0": 0.2, "x1": 0.5, "y1": pytest.approx(0.3)}]


@pytest.mark.parametrize("defect", [
    "masked", "non_text", "changed_source", "no_spans", "invalid_span", "wrong_page",
    "bad_bounds", "no_pages", "bad_page_rows", "bad_word", "bad_offset",
    "bad_rectangle", "bad_word_text", "overlap", "gap", "no_words",
])
def test_missing_or_untrusted_quote_geometry_is_not_partially_rendered(mapped, defect):
    source = SOURCE
    quote = deepcopy(mapped.quote)
    geometry = deepcopy(mapped.geometry)
    ranges = {1: (0, len(source))}
    rows = geometry["pages"]["1"]
    if defect == "masked":
        quote["text"] = "[REDACTED]"
    elif defect == "non_text":
        quote["text"] = None
    elif defect == "changed_source":
        source = "OTHER PAYMENT DUE"
    elif defect == "no_spans":
        quote["original_spans"] = []
    elif defect == "invalid_span":
        quote["original_spans"] = ["bad"]
    elif defect == "wrong_page":
        quote["original_spans"][0]["page"] = 2
    elif defect == "bad_bounds":
        quote["original_spans"][0]["end"] = len(source) + 1
    elif defect == "no_pages":
        geometry["pages"] = None
    elif defect == "bad_page_rows":
        geometry["pages"]["1"] = "bad"
    elif defect == "bad_word":
        rows[1] = None
    elif defect == "bad_offset":
        rows[1]["end"] = "13"
    elif defect == "bad_rectangle":
        rows[1]["width"] = 0
    elif defect == "bad_word_text":
        rows[1]["text"] = "WRONG"
    elif defect == "overlap":
        rows.insert(2, deepcopy(rows[1]))
    elif defect == "gap":
        quote["original_spans"][0]["start"] = 0
        rows.pop(0)
    elif defect == "no_words":
        geometry["pages"]["1"] = []
    assert quote_boxes(quote, parsed_text=source, geometry=geometry, ranges=ranges) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tsv_outcome", ["aligned", "bad_geometry", "timeout"])
async def test_ocr_ingestion_uses_one_tsv_pass(tmp_path, monkeypatch, tsv_outcome):
    # Use actual PyMuPDF/Pillow rasterization, but a deterministic fake Tesseract
    # adapter so CI covers all paths even without the system OCR binary.
    import fitz
    from PIL import Image

    from src.documents.adapters.parsers import pdf_file_parser as parser_module

    pdf_path = tmp_path / "synthetic.pdf"
    with fitz.open() as pdf:
        pdf.new_page(width=200, height=200)
        pdf.save(pdf_path)
    data = deepcopy(DATA)
    data.update(block_num=[1, 1, 1], par_num=[1, 1, 1], line_num=[1, 1, 1])
    if tsv_outcome == "bad_geometry":
        data["left"][1] = -1
    fake = SimpleNamespace(
        image_to_string=Mock(return_value="  " + SOURCE + "\n"),
        image_to_data=Mock(return_value=data),
        Output=SimpleNamespace(DICT="dict"),
    )
    if tsv_outcome == "timeout":
        fake.image_to_data.side_effect = RuntimeError("Tesseract process timeout")
    monkeypatch.setattr(parser_module, "OCR_AVAILABLE", True)
    monkeypatch.setattr(parser_module, "pytesseract", fake)
    monkeypatch.setattr(parser_module, "Image", Image)
    monkeypatch.delenv("C2PRO_N4_ENGINE", raising=False)

    blocks = await parser_module.PDFFileParser(ocr_language="eng").extract_text_and_offsets(pdf_path)

    fake.image_to_string.assert_not_called()
    fake.image_to_data.assert_called_once()
    assert fake.image_to_data.call_args.kwargs["timeout"] == 120
    if tsv_outcome == "timeout":
        assert blocks == []
        assert blocks.page_diagnostics[0]["status"] == "OCR_FAILED"
        assert blocks.ocr_diagnostics[0]["outcome"] == "failed"
        return
    assert len(blocks) == 1
    assert blocks[0]["text"] == SOURCE
    assert blocks[0]["ocr"] is True
    assert blocks.page_diagnostics[0]["status"] == "OCR_ONLY"
    assert blocks.ocr_diagnostics == [{"page": 1, "reason": "no_native_text", "outcome": "succeeded"}]
    if tsv_outcome == "aligned":
        assert [word["text"] for word in blocks[0]["ocr_word_boxes"]] == DATA["text"]
    else:
        assert "ocr_word_boxes" not in blocks[0]
