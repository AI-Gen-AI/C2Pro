"""Revision-bound, observed OCR word geometry. Never infer geometry from a page rectangle."""
from __future__ import annotations

import math
import re
from hashlib import sha256
from typing import Any

OCR_BOXES_KEY = "ocr_word_boxes_by_revision"
VERIFIED = frozenset({"VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED"})


def words_from_tesseract(
    text: str, data: dict[str, Any], width: int, height: int,
) -> list[dict[str, Any]]:
    """Align the *existing* OCR text with TSV words, exactly apart from whitespace.

    Preserve the original text/offsets (including newlines). If Tesseract's
    text and data outputs disagree, do not manufacture a partial alignment.
    """
    if width <= 0 or height <= 0:
        return []
    tokens = list(re.finditer(r"\S+", text))
    try:
        indices = [i for i, word in enumerate(data["text"]) if str(word).strip()]
        if [str(data["text"][i]).strip() for i in indices] != [m.group() for m in tokens]:
            return []
        rows = []
        for i, token in zip(indices, tokens, strict=True):
            left, top, w, h = (int(data[key][i]) for key in ("left", "top", "width", "height"))
            if not (0 <= left < left + w <= width and 0 <= top < top + h <= height):
                return []
            rows.append({
                "text": token.group(), "start": token.start(), "end": token.end(),
                "x": left / width, "y": top / height,
                "width": w / width, "height": h / height,
            })
        return rows
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return []


def _rectangle(word: dict[str, Any]) -> tuple[float, float, float, float] | None:
    try:
        x, y, w, h = (word[k] for k in ("x", "y", "width", "height"))
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (x, y, w, h)):
            return None
        # Small rounding error at the raster edge is not an out-of-page box.
        if not (0 <= x < x + w <= 1 + 1e-12 and 0 <= y < y + h <= 1 + 1e-12):
            return None
        return float(x), float(y), min(1.0, x + w), min(1.0, y + h)
    except (KeyError, TypeError, OverflowError, ValueError):
        return None


def _aligned_words(text: str, rows: object) -> bool:
    if not isinstance(rows, list) or not rows:
        return False
    tokens = list(re.finditer(r"\S+", text))
    return len(tokens) == len(rows) and all(
        isinstance(word, dict)
        and type(word.get("start")) is int and type(word.get("end")) is int
        and word["start"] == token.start() and word["end"] == token.end()
        and word.get("text") == token.group() and _rectangle(word) is not None
        for word, token in zip(rows, tokens, strict=True)
    )


def build_geometry(
    lineage: dict[str, Any], parsed_text: str,
    words_by_block: dict[int, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    """Store absolute character offsets, pinned to exactly the A11 source."""
    digest = sha256(parsed_text.encode("utf-8")).hexdigest()
    if (
        lineage.get("status") != "OBSERVED_ONLY"
        or lineage.get("parsed_text_sha256") != digest
        or not isinstance(lineage.get("revision_id"), str)
        or not isinstance(lineage.get("blob_hash"), str)
        or not isinstance(lineage.get("spans"), list)
    ):
        return None
    pages: dict[str, list[dict[str, Any]]] = {}
    for span in lineage["spans"]:
        if not isinstance(span, dict) or span.get("method") != "OCR" or span.get("page_verified") is not True:
            continue
        page, start, end, index = (span.get(k) for k in ("page", "start_offset", "end_offset", "block_index"))
        if (
            type(page) is not int or page < 1
            or type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(parsed_text)
            or type(index) is not int
        ):
            continue
        rows = words_by_block.get(index, [])
        if not _aligned_words(parsed_text[start:end], rows):
            continue
        pages.setdefault(str(page), []).extend(
            {**word, "start": start + word["start"], "end": start + word["end"]}
            for word in rows
        )
    if not pages:
        return None
    return {
        "schema": "ocr-word-boxes-v1", "revision_id": lineage["revision_id"],
        "blob_hash": lineage["blob_hash"], "parsed_text_sha256": digest,
        "pages": pages,
    }


def record_geometry(
    metadata: dict[str, Any], lineage: dict[str, Any], parsed_text: str,
    blocks: list[dict[str, Any]],
) -> None:
    # Block order must be precisely that used by record_revision_page_spans.
    words = {
        index: block["ocr_word_boxes"]
        for index, block in enumerate(blocks)
        if block.get("ocr") is True and isinstance(block.get("ocr_word_boxes"), list)
    }
    mapped = metadata.get(OCR_BOXES_KEY)
    entries = dict(mapped) if isinstance(mapped, dict) else {}
    rid = lineage["revision_id"]
    entry = build_geometry(lineage, parsed_text, words)
    if entry is not None:
        entries[rid] = entry
    else:
        entries.pop(rid, None)
    if entries:
        metadata[OCR_BOXES_KEY] = entries
    else:
        metadata.pop(OCR_BOXES_KEY, None)


def page_ranges(
    parsed_text: str, physical_map: dict[str, Any],
) -> dict[int, tuple[int, int]]:
    """Same partition as N4 physical_pages: inter-page whitespace belongs to the previous page."""
    rows = physical_map.get("spans")
    if not isinstance(rows, list) or not rows:
        return {}
    result = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            return {}
        page, start, end = (row.get(k) for k in ("page", "start_offset", "end_offset"))
        if type(page) is not int or type(start) is not int or type(end) is not int:
            return {}
        if index == 0:
            begin = 0
        else:
            begin = start
        following = rows[index + 1] if index + 1 < len(rows) else None
        stop = following.get("start_offset") if isinstance(following, dict) else len(parsed_text)
        if type(stop) is not int or not 0 <= begin <= start < end <= stop <= len(parsed_text):
            return {}
        if parsed_text[begin:start].strip() or parsed_text[end:stop].strip() or page in result:
            return {}
        result[page] = (begin, stop)
    return result


def quote_boxes(
    quote: dict[str, Any], *, parsed_text: str, geometry: dict[str, Any],
    ranges: dict[int, tuple[int, int]],
) -> list[dict[str, Any]]:
    """Project WP4's original spans, never search for an alternative occurrence.

    Require complete non-whitespace coverage on every span. Omit boxes for
    ambiguous, unverified, redacted, native-only, stale or partly mapped quotes.
    """
    if (
        quote.get("status") not in VERIFIED or quote.get("ambiguous") is True
        or not isinstance(quote.get("text"), str) or "[REDACTED" in quote["text"].upper()
        or quote.get("original_sha256") != geometry.get("parsed_text_sha256")
        or geometry.get("parsed_text_sha256") != sha256(parsed_text.encode("utf-8")).hexdigest()
    ):
        return []
    spans = quote.get("original_spans")
    pages = geometry.get("pages")
    if not isinstance(spans, list) or not spans or not isinstance(pages, dict):
        return []
    boxes = []
    previous_page = 0
    for span in spans:
        if not isinstance(span, dict):
            return []
        page, start, end = (span.get(k) for k in ("page", "start", "end"))
        if (
            type(page) is not int or page <= previous_page or page not in ranges
            or type(start) is not int or type(end) is not int
        ):
            return []
        base, limit = ranges[page]
        if not 0 <= start < end <= limit - base:
            return []
        lo, hi = base + start, base + end
        rows = pages.get(str(page))
        if not isinstance(rows, list):
            return []
        cursor = lo
        for word in rows:
            if not isinstance(word, dict):
                return []
            a, b = word.get("start"), word.get("end")
            if type(a) is not int or type(b) is not int or not base <= a < b <= limit:
                return []
            if b <= lo or a >= hi:
                continue
            rect = _rectangle(word)
            if (
                rect is None or parsed_text[a:b] != word.get("text")
                or max(lo, a) < cursor or parsed_text[cursor:max(lo, a)].strip()
            ):
                return []
            x0, y0, x1, y1 = rect
            boxes.append({"page": page, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
            cursor = min(hi, b)
        if cursor == lo or parsed_text[cursor:hi].strip():
            return []
        previous_page = page
    return boxes
