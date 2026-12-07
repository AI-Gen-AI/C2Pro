"""Deterministic, fail-closed verification for global review citations (WP4).

Physical pages must be original pre-N2 parser text. The optional document
and offset arguments bind page slices to the exact global N2 input.
Verification establishes literal support, not truth of a finding's analysis,
legal interpretation, or semantic entailment. The context guard deliberately
rejects excerpts omitting a nearby sentence's negation or exception.
No source text, recovered PII, model calls, logging or persistence here.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
from typing import Any, Literal, Protocol

from rapidfuzz import fuzz

from src.anonymizer.application.anonymization_service import (
    AnonymizationService,
    AnonymizationStrategy,
    map_span_to_original,
)
from src.anonymizer.domain.pii_detector_service import DetectedPii, PiiType

__all__ = [
    "FigureWarning",
    "FindingStatus",
    "FindingVerification",
    "QuoteInput",
    "QuoteLike",
    "QuoteSpan",
    "QuoteStatus",
    "QuoteVerification",
    "verify_finding",
]

QuoteStatus = Literal["VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED", "NOT_VERIFIED"]
FindingStatus = Literal["VERIFIED", "PARTIAL", "NOT_VERIFIED"]
_REDACTED = "[REDACTED]"
_MASK = "\ue000"
_NEGATIONS = frozenset({
    "no", "ni", "sin", "salvo", "excepto", "nunca", "jamás",
    "ningún", "ninguna", "ninguno", "tampoco",
    "not", "nor", "without", "unless", "except", "never", "neither",
})
_QUOTE_REPLACEMENTS: dict[str, str | int | None] = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
}
_QUOTE_TRANSLATION = str.maketrans(_QUOTE_REPLACEMENTS)
# Keep decimal punctuation, signs and percentages in the same token.
# Word boundaries prevent a quote of 5 from matching 15 or 5.2.
_TOKEN = re.compile(r"\ue000|(?<!\w)[+\-\u2212]?\d+(?:[.,]\d+)*(?:[ \t]*%)?(?!\w)|\w+|[^\w\s]")
_DEHYPHENATE = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\r?\n[ \t]*(?=[^\W\d_])")
_FIGURE = re.compile(r"(?<!\w)[+\-\u2212]?\d+(?:[.,]\d+)*(?:[ \t]*%)?(?!\w|[.,]\d)")
_CALC_TOKEN = re.compile(r"\d+(?:[.,]\d+)*(?:[ \t]*%)?|[()+\-\u2212*/\u00d7\u00f7xX]")
_EQUATION = re.compile(
    r"(?<!\w)(?P<left>[($\u20ac\u00a3+\-\u2212\d][\d.,%+\-\u2212*/\u00d7\u00f7xX() $\u20ac\u00a3\t]*?)"
    r"[ \t]*=[ \t]*[$\u20ac\u00a3]?[ \t]*(?P<right>[+\-\u2212]?\d+(?:[.,]\d+)*(?:[ \t]*%)?)"
    r"(?!\w|[.,]\d)"
)


class QuoteLike(Protocol):
    @property
    def text(self) -> str: ...

    @property
    def page(self) -> int: ...


@dataclass(frozen=True)
class QuoteInput:
    text: str
    page: int


@dataclass(frozen=True)
class QuoteSpan:
    """Zero-based, half-open character offsets in one original physical page."""

    page: int
    start: int
    end: int


@dataclass(frozen=True)
class QuoteVerification:
    status: QuoteStatus
    claimed_page: int
    actual_page: int | None = None
    actual_pages: tuple[int, ...] = ()
    start: int | None = None
    end: int | None = None
    spans: tuple[QuoteSpan, ...] = ()
    ambiguous: bool = False
    occurrences: int = 0


@dataclass(frozen=True)
class FigureWarning:
    figure: str
    code: Literal["UNSUPPORTED_FIGURE"] = "UNSUPPORTED_FIGURE"


@dataclass(frozen=True)
class FindingVerification:
    cross_check_status: FindingStatus
    quotes: tuple[QuoteVerification, ...]
    warnings: tuple[FigureWarning, ...]


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTE_TRANSLATION)
    return " ".join(_DEHYPHENATE.sub("", text).split())


@dataclass(frozen=True)
class _MappedText:
    text: str
    origins: tuple[QuoteSpan | None, ...]


def _merge_origin(a: QuoteSpan | None, b: QuoteSpan | None) -> QuoteSpan | None:
    if a is None:
        return b
    if b is None:
        return a
    if a.page != b.page:
        # A synthetic join between pages is never an anchor.
        return None
    return QuoteSpan(a.page, min(a.start, b.start), max(a.end, b.end))


@dataclass(frozen=True)
class _SourcePage:
    text: str
    redacted_spans: tuple[tuple[int, int], ...] = ()

    def mapped(self, page: int) -> _MappedText:
        origins: list[QuoteSpan | None] = []
        cursor = 0
        for start, end in self.redacted_spans:
            origins.extend(QuoteSpan(page, i, i + 1) for i in range(cursor, start))
            origins.append(QuoteSpan(page, start, end))
            cursor = end
        remaining = len(self.text) - len(origins)
        origins.extend(QuoteSpan(page, i, i + 1) for i in range(cursor, cursor + remaining))
        return _MappedText(self.text, tuple(origins))


class _ProvenanceError(ValueError):
    """A verified candidate could not be tied to original coordinates."""


def _normalize_mapped(source: _MappedText) -> _MappedText:
    """Carry origin through the exact WP4 normalization, including NFKC.

    NFKD decomposition, canonical ordering, then NFC composition preserve
    origins for ligatures, combining characters and Hangul. Removed line-end
    hyphens are attached to the preceding origin; collapsed whitespace is
    mapped to its source range. A synthetic inter-page separator has no origin.
    """
    decomposed: list[tuple[str, QuoteSpan | None]] = []
    pending: list[tuple[str, QuoteSpan | None]] = []
    for char, origin in zip(source.text, source.origins, strict=True):
        for part in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(part) == 0:
                decomposed.extend(sorted(pending, key=lambda item: unicodedata.combining(item[0])))
                pending.clear()
                decomposed.append((part, origin))
            else:
                pending.append((part, origin))
    decomposed.extend(sorted(pending, key=lambda item: unicodedata.combining(item[0])))

    chars: list[str] = []
    origins: list[QuoteSpan | None] = []
    starter: int | None = None
    last_class = 0
    for char, origin in decomposed:
        combining = unicodedata.combining(char)
        if starter is not None and (last_class < combining or last_class == 0):
            composed = unicodedata.normalize("NFC", chars[starter] + char)
            if len(composed) == 1:
                chars[starter] = composed
                origins[starter] = _merge_origin(origins[starter], origin)
                continue
        if combining == 0:
            starter = len(chars)
        chars.append(char)
        origins.append(origin)
        last_class = combining

    translated = "".join(chars).translate(_QUOTE_TRANSLATION)
    kept: list[str] = []
    kept_origins: list[QuoteSpan | None] = []
    cursor = 0
    for match in _DEHYPHENATE.finditer(translated):
        kept.extend(translated[cursor:match.start()])
        kept_origins.extend(origins[cursor:match.start()])
        if kept_origins:
            for origin in origins[match.start():match.end()]:
                previous = kept_origins[-1]
                if previous is not None and origin is not None and previous.page == origin.page:
                    kept_origins[-1] = _merge_origin(previous, origin)
        cursor = match.end()
    kept.extend(translated[cursor:])
    kept_origins.extend(origins[cursor:])

    joined = "".join(kept)
    words = list(re.finditer(r"\S+", joined))
    normalized_origins: list[QuoteSpan | None] = []
    for index, word in enumerate(words):
        if index:
            space_origin: QuoteSpan | None = None
            for origin in kept_origins[words[index - 1].end():word.start()]:
                space_origin = _merge_origin(space_origin, origin)
            normalized_origins.append(space_origin)
        normalized_origins.extend(kept_origins[word.start():word.end()])
    normalized = " ".join(word.group() for word in words)
    # Never publish invented coordinates if a transformation diverges.
    if normalized != _normalize(source.text):
        raise _ProvenanceError("normalization provenance mismatch")
    return _MappedText(normalized, tuple(normalized_origins))


def _project_span(source: _MappedText, start: int, end: int) -> tuple[QuoteSpan, ...]:
    by_page: dict[int, QuoteSpan] = {}
    for origin in source.origins[start:end]:
        if origin is not None:
            current = by_page.get(origin.page, origin)
            by_page[origin.page] = QuoteSpan(
                origin.page, min(current.start, origin.start), max(current.end, origin.end),
            )
    return tuple(by_page[page] for page in sorted(by_page))


def _strict_occurrences(
    source: str, quote: str, crossing: tuple[int, int] | None = None,
) -> tuple[tuple[int, int], ...]:
    """Enumerate strict token matches only after the existing verifier accepts.

    This adds ambiguity metadata; it never admits a new quote or page.
    """
    tokens = list(_TOKEN.finditer(source))
    values = tuple(_token_value(token.group()) for token in tokens)
    expected = _token_values(quote)
    if not expected:
        return ()
    result: list[tuple[int, int]] = []
    for index in range(len(tokens) - len(expected) + 1):
        if values[index:index + len(expected)] != expected:
            continue
        start = tokens[index].start()
        end = tokens[index + len(expected) - 1].end()
        if _span_matches(source, start, end, quote, tokens, crossing):
            result.append((start, end))
    return tuple(result)


def _with_spans(
    status: QuoteStatus, claimed: int, page: int, pages: tuple[int, ...],
    candidates: set[tuple[QuoteSpan, ...]],
) -> QuoteVerification:
    # Deduplicate NFKC expansions that refer to the same original range.
    valid = [spans for spans in candidates if tuple(s.page for s in spans) == pages]
    if not valid:
        # Missing provenance cannot be represented as a verified anchor.
        return QuoteVerification("NOT_VERIFIED", claimed)
    first = min(valid, key=lambda spans: tuple((s.start, s.end) for s in spans))
    return QuoteVerification(
        status, claimed, page, pages, first[0].start, first[0].end,
        first, len(valid) > 1, len(valid),
    )


def _token_value(token: str) -> str:
    # Whitespace before % is a formatting difference, not a value change.
    return token.replace(" ", "").replace("\t", "")


def _token_values(text: str) -> tuple[str, ...]:
    return tuple(_token_value(m.group()) for m in _TOKEN.finditer(text))


_LIST_MARKER = re.compile(r"^(?:[a-z]|[ivx]{1,4}|\d{1,2})$", re.IGNORECASE)
_SENTENCE_END = frozenset({".", "!", "?"})
_ITEM_SEPARATORS = frozenset({":", ";", ",", "and", "or", "y", "o", "e", "u"})
_CLAUSE_NUMBER = re.compile(r"^\d+(?:\.\d+)*$")
# Drafting formulas whose negation word does not negate the text around them.
# "closed": complete formulas, exempt anywhere outside the quote.
# "opening": exempt only when they open the clause ("2.2 Without limiting
# Clause 2.1, ..."); mid-sentence ("works without limiting its liability")
# they are real negations. Never exempt when the formula overlaps the quote.
_NON_NEGATING_FORMULAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("closed", ("except", "where", "the", "context", "otherwise", "requires")),
    ("closed", ("except", "where", "the", "context", "requires", "otherwise")),
    ("closed", ("unless", "the", "context", "otherwise", "requires")),
    ("closed", ("unless", "the", "context", "requires", "otherwise")),
    ("closed", ("salvo", "que", "el", "contexto", "exija", "otra", "cosa")),
    ("closed", ("salvo", "que", "el", "contexto", "requiera", "otra", "cosa")),
    ("closed", ("including", "without", "limitation")),
    ("closed", ("including", "but", "not", "limited", "to")),
    ("closed", ("incluyendo", "sin", "limitación")),
    ("closed", ("incluyendo", "sin", "carácter", "limitativo")),
    ("opening", ("without", "limiting")),
    ("opening", ("without", "prejudice", "to")),
    ("opening", ("sin", "perjuicio", "de")),
)
_ROMAN = {"i": 1, "v": 5, "x": 10}


def _marker_at(tokens: Sequence[re.Match[str]], index: int) -> str | None:
    """The list marker starting at tokens[index]: "(c)", "c)", "(iv)", "(2)"."""
    values = [t.group() for t in tokens[index : index + 3]]
    if len(values) >= 3 and values[0] == "(" and values[2] == ")" and _LIST_MARKER.match(values[1]):
        return values[1].casefold()
    if len(values) >= 2 and values[1] == ")" and _LIST_MARKER.match(values[0]):
        return values[0].casefold()
    return None


def _item_marker_at(tokens: Sequence[re.Match[str]], index: int) -> str | None:
    """A marker that opens an enumerated item: after a separator or a sentence start.

    "(i)" after an ordinary word ("do the following (i) ...") is not accepted
    as an item, so no independence is assumed for it.
    """
    marker = _marker_at(tokens, index)
    if marker is None:
        return None
    if index == 0:
        return marker
    previous = tokens[index - 1].group().casefold()
    return marker if previous in _ITEM_SEPARATORS or previous in _SENTENCE_END else None


def _roman_value(value: str) -> int | None:
    if not value or any(char not in _ROMAN for char in value):
        return None
    total = 0
    for index, char in enumerate(value):
        current = _ROMAN[char]
        following = _ROMAN[value[index + 1]] if index + 1 < len(value) else 0
        total += -current if current < following else current
    return total


def _to_roman(value: int) -> str:
    out = ""
    for number, letters in ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while value >= number:
            out, value = out + letters, value - number
    return out


def _predecessors(marker: str) -> dict[str, str | None]:
    """Previous marker under each reading (None: the marker opens its list)."""
    readings: dict[str, str | None] = {}
    if marker.isdigit():
        readings["digit"] = None if int(marker) <= 1 else str(int(marker) - 1)
    if len(marker) == 1 and marker.isalpha():
        readings["letter"] = None if marker == "a" else chr(ord(marker) - 1)
    roman = _roman_value(marker)
    if roman is not None:
        readings["roman"] = None if roman == 1 else _to_roman(roman - 1)
    return readings


def _list_start(tokens: Sequence[re.Match[str]], position: int, marker: str, floor: int) -> int | None:
    """Position of the first item of the list that `marker` belongs to.

    The whole chain (c)->(b)->(a) must be found as item markers in the same
    sentence; otherwise independence is not shown and None is returned. Among
    readings ("(i)" letter or roman) the latest start is used: it skips the
    fewest preceding words.
    """
    starts: list[int] = []
    for reading in _predecessors(marker):
        current, pos = marker, position
        while pos >= 0:
            wanted = _predecessors(current).get(reading, "")
            if wanted is None:
                break
            pos = next(
                (j for j in range(pos - 1, floor - 1, -1) if wanted and _item_marker_at(tokens, j) == wanted),
                -1,
            )
            current = wanted or current
        if pos >= 0:
            starts.append(pos)
    return max(starts) if starts else None


def _is_next_sibling(own: str, candidate: str) -> bool:
    """(c)->(d), (ii)->(iii), (2)->(3). (h)->(i) is ambiguous (roman sub-item)."""
    if own == "h" and candidate == "i":
        return False
    if own.isdigit() and candidate.isdigit():
        return int(candidate) == int(own) + 1
    if len(own) == 1 and len(candidate) == 1 and ord(candidate) == ord(own) + 1:
        return True
    own_roman, candidate_roman = _roman_value(own), _roman_value(candidate)
    return own_roman is not None and candidate_roman == own_roman + 1


def _formula_at(tokens: Sequence[re.Match[str]], index: int) -> tuple[str, int, int] | None:
    """(kind, first, last) of a drafting formula containing tokens[index]; commas ignored."""
    low, high = max(0, index - 12), min(len(tokens), index + 12)
    positions = [i for i in range(low, high) if tokens[i].group() != ","]
    values = [tokens[i].group().casefold() for i in positions]
    here = positions.index(index)
    for kind, formula in _NON_NEGATING_FORMULAS:
        for offset, word in enumerate(formula):
            start = here - offset
            if word == values[here] and start >= 0 and tuple(values[start : start + len(formula)]) == formula:
                return kind, positions[start], positions[start + len(formula) - 1]
    return None


def _opens_clause(tokens: Sequence[re.Match[str]], index: int) -> bool:
    if index == 0:
        return True
    previous = tokens[index - 1].group()
    return previous in _SENTENCE_END or previous in {":", ";", ")"} or bool(_CLAUSE_NUMBER.match(previous))


def _is_negation(tokens: Sequence[re.Match[str]], index: int, first: int, last: int) -> bool:
    if tokens[index].group().casefold() not in _NEGATIONS:
        return False
    formula = _formula_at(tokens, index)
    if formula is None:
        return True
    kind, start, end = formula
    if start < last and end >= first:
        return True  # the quote omits part of the formula itself
    return kind == "opening" and not _opens_clause(tokens, start)


def _context_ok(tokens: Sequence[re.Match[str]], first: int, last: int) -> bool:
    """Reject omitted negations and exceptions in the same clause.

    The clause is the sentence (up to . ! ?). Inside a demonstrable enumeration
    (every marker back to (a)/(i)/(1) opens an item after a separator), a quote
    is checked against its own item and the list lead-in, skipping only earlier
    siblings. Forward, only ";" + the next sibling marker closes the item; ":"
    and any other marker may introduce subordinate text and are scanned. When
    independence cannot be shown, the whole sentence is scanned. Conservative
    lexical check, not a semantic or contractual analysis.
    """
    sentence = next(
        (i + 1 for i in range(first - 1, -1, -1) if tokens[i].group() in _SENTENCE_END), 0
    )
    own_position = next(
        (i for i in range(first, sentence - 1, -1) if _item_marker_at(tokens, i)), None
    )
    own = _item_marker_at(tokens, own_position) if own_position is not None else None
    start = (
        _list_start(tokens, own_position, own, sentence)
        if own is not None and own_position is not None
        else None
    )
    if start is None or own_position is None:
        ranges = [(sentence, first)]
    else:
        ranges = [(sentence, start), (own_position, first)]
    for low, high in ranges:
        if any(_is_negation(tokens, i, first, last) for i in range(low, high)):
            return False
    for index in range(last - 1, len(tokens)):
        value = tokens[index].group()
        if value in _SENTENCE_END:
            break
        if value == ";" and own is not None and start is not None:
            following = index + 1
            if following < len(tokens) and tokens[following].group().casefold() in {"and", "or", "y", "o"}:
                following += 1
            candidate = _item_marker_at(tokens, following)
            if candidate is not None and _is_next_sibling(own, candidate):
                break
        if index >= last and _is_negation(tokens, index, first, last):
            return False
    return True


def _span_matches(
    source: str,
    start: int,
    end: int,
    quote: str,
    tokens: Sequence[re.Match[str]],
    crossing: tuple[int, int] | None = None,
) -> bool:
    if not 0 <= start < end <= len(source):
        return False
    if crossing is not None and not (start < crossing[0] and end > crossing[1]):
        return False
    expected = _token_values(quote)
    if not expected:
        return False
    for index, token in enumerate(tokens):
        if token.start() != start:
            continue
        selected = tokens[index:index + len(expected)]
        if len(selected) != len(expected) or selected[-1].end() != end:
            return False
        actual = tuple(_token_value(item.group()) for item in selected)
        return actual == expected and _context_ok(tokens, index, index + len(expected))
    return False


def _literal_occurrences(
    source: str, quote: str, crossing: tuple[int, int] | None = None,
) -> Iterator[tuple[int, int]]:
    if not quote:
        return
    tokens = list(_TOKEN.finditer(source))
    start = source.find(quote)
    while start >= 0:
        end = start + len(quote)
        if _span_matches(source, start, end, quote, tokens, crossing):
            yield start, end
        start = source.find(quote, start + 1)


def _literal_match(
    source: str, quote: str, crossing: tuple[int, int] | None = None,
) -> bool:
    return next(_literal_occurrences(source, quote, crossing), None) is not None


def _normalized_match(
    source: str, quote: str, crossing: tuple[int, int] | None = None,
) -> bool:
    """Inputs already normalized. Fuzzy score is never evidence."""
    if _literal_match(source, quote, crossing):
        return True
    if not quote or not source:
        return False
    # RapidFuzz only proposes a candidate. A changed word, number, sign,
    # negation or punctuation token cannot pass the exact token comparison.
    candidate = fuzz.partial_ratio_alignment(quote, source, score_cutoff=85.0)
    if candidate is None:
        return False
    return _span_matches(
        source, candidate.dest_start, candidate.dest_end,
        quote, list(_TOKEN.finditer(source)), crossing,
    )


def _original_layout(
    pages: Mapping[int, str],
    original_document_text: str | None,
    page_offsets: Mapping[int, int] | None,
) -> tuple[str, dict[int, int]] | None:
    if original_document_text is None and page_offsets is None:
        offsets: dict[int, int] = {}
        pieces: list[str] = []
        cursor = 0
        for number, body in sorted(pages.items()):
            # Product parser joins non-empty page/block slices with two newlines.
            if body:
                if pieces:
                    cursor += 2
                offsets[number] = cursor
                pieces.append(body)
                cursor += len(body)
        return "\n\n".join(pieces), offsets
    if original_document_text is None or page_offsets is None:
        return None
    offsets = {}
    previous_end = 0
    for number, body in sorted(pages.items()):
        if not body:
            continue
        start = page_offsets.get(number)
        if type(start) is not int or start < previous_end:
            return None
        end = start + len(body)
        if original_document_text[start:end] != body:
            return None
        offsets[number] = start
        previous_end = end
    return original_document_text, offsets


def _masked_pages(
    pages: Mapping[int, str],
    redactions: list[dict[str, Any]],
    original_document_text: str | None,
    page_offsets: Mapping[int, int] | None,
) -> dict[int, _SourcePage] | None:
    """Recreate only actual N2 REDACT spans; retain their original page ranges."""
    layout = _original_layout(pages, original_document_text, page_offsets)
    if layout is None:
        return None
    original, offsets = layout
    if _MASK in original:
        return None
    try:
        items = []
        for row in redactions:
            start, end, value = row["start"], row["end"], row["text"]
            if (
                type(start) is not int or type(end) is not int
                or not isinstance(value, str) or not 0 <= start < end <= len(original)
                or original[start:end] != value
            ):
                return None
            items.append(DetectedPii(value, PiiType[row["type"]], start, end))
        chosen = AnonymizationService._select_non_overlapping_items(
            items, dict.fromkeys(PiiType, AnonymizationStrategy.REDACT),
        )
        verified_spans: list[tuple[int, int]] = []
        delta = 0
        for item in sorted(chosen, key=lambda row: row.start):
            left = item.start + delta
            right = left + len(_REDACTED)
            original_span = map_span_to_original(left, right, redactions)
            if original_span != (item.start, item.end):
                return None
            verified_spans.append(original_span)
            delta += len(_REDACTED) - (item.end - item.start)
    except (KeyError, TypeError, ValueError):
        return None

    result: dict[int, _SourcePage] = {}
    for page, body in pages.items():
        if not body:
            result[page] = _SourcePage("")
            continue
        start = offsets[page]
        end = start + len(body)
        local: list[tuple[int, int]] = []
        for left, right in verified_spans:
            if right <= start or left >= end:
                continue
            if left < start or right > end:
                # A partially mapped redaction cannot authorize any mask.
                return None
            local.append((left - start, right - start))
        safe = body
        for left, right in reversed(local):
            safe = safe[:left] + _MASK + safe[right:]
        result[page] = _SourcePage(safe, tuple(local))
    return result


def _edge_lines(text: str) -> tuple[str, ...]:
    return tuple(line for line in text.splitlines() if line.strip())


def _repeated_edges(pages: Mapping[int, str]) -> tuple[set[str], set[str]]:
    heads: Counter[str] = Counter()
    feet: Counter[str] = Counter()
    for body in pages.values():
        lines = _edge_lines(body)
        if len(lines) < 3:
            continue
        # On short pages the interior lines cannot be safely distinguished
        # from a second header/footer. Never remove a substantive repeated
        # edge containing a negation, exception, number or redaction marker.
        width = 2 if len(lines) >= 5 else 1
        for edge, counts in ((lines[:width], heads), (lines[-width:], feet)):
            safe = {_normalize(line) for line in edge
                    if not any(token.casefold() in _NEGATIONS or token == _MASK
                               for token in _token_values(_normalize(line)))
                    and not _figures(line)}
            counts.update(safe)
    threshold = max(2, math.ceil(len(pages) / 2))
    return (
        {line for line, count in heads.items() if count >= threshold},
        {line for line, count in feet.items() if count >= threshold},
    )


@dataclass(frozen=True)
class _Boundary:
    text: str
    first: int
    last: int
    head: bool

    def mapped(self, source: _MappedText) -> _MappedText:
        lines = source.text.splitlines()
        chunks = source.text.splitlines(keepends=True)
        origins: list[QuoteSpan | None] = []
        cursor = 0
        for index, (line, chunk) in enumerate(zip(lines, chunks, strict=True)):
            if self.first <= index < self.last:
                origins.extend(source.origins[cursor:cursor + len(line)])
                if index + 1 < self.last:
                    newline_origin: QuoteSpan | None = None
                    for origin in source.origins[cursor + len(line):cursor + len(chunk)]:
                        newline_origin = _merge_origin(newline_origin, origin)
                    origins.append(newline_origin)
            cursor += len(chunk)
        joined = "\n".join(lines[self.first:self.last])
        offset = len(joined) - len(joined.lstrip()) if self.head else 0
        return _MappedText(self.text, tuple(origins[offset:offset + len(self.text)]))


def _strip_boundary(text: str, repeated: set[str], *, head: bool) -> _Boundary:
    lines = text.splitlines()
    first, last = 0, len(lines)
    for _ in range(2):
        while first < last and not (lines[first] if head else lines[last - 1]).strip():
            if head:
                first += 1
            else:
                last -= 1
        if last - first <= 1:
            break
        edge = lines[first] if head else lines[last - 1]
        if _normalize(edge) not in repeated:
            break
        if head:
            first += 1
        else:
            last -= 1
    joined = "\n".join(lines[first:last])
    return _Boundary(joined.lstrip() if head else joined.rstrip(), first, last, head)


def _cross_page_match(
    left: str, right: str, quote: str, heads: set[str], feet: set[str],
) -> tuple[_Boundary, _Boundary, tuple[int, int]] | None:
    left_boundary = _strip_boundary(left, feet, head=False)
    right_boundary = _strip_boundary(right, heads, head=True)
    left, right = left_boundary.text, right_boundary.text
    if not left or not right:
        return None
    combined = left + "\n" + right
    normalized = _normalize(combined)
    boundary = len(_normalize(left))
    if _DEHYPHENATE.search(left[-2:] + "\n" + right[:1]):
        boundary -= 1
        after_boundary = boundary
    else:
        after_boundary = boundary + 1
    crossing = (boundary, after_boundary)
    if _normalized_match(normalized, _normalize(quote), crossing):
        return left_boundary, right_boundary, crossing
    return None


def _search_order(page: int, pages: Mapping[int, str]) -> list[int]:
    # Claimed page, physical neighbours, then the rest ordered by distance.
    return sorted(pages, key=lambda number: (abs(number - page), number))


def _verify_quote(
    quote: QuoteLike,
    original_pages: Mapping[int, str],
    masked: Mapping[int, _SourcePage] | None,
) -> QuoteVerification:
    claimed = quote.page
    original_quote = quote.text
    if not original_quote.strip() or _MASK in original_quote:
        return QuoteVerification("NOT_VERIFIED", claimed)
    has_mask = _REDACTED in original_quote
    if has_mask and masked is None:
        return QuoteVerification("NOT_VERIFIED", claimed)
    page_sources = (masked if has_mask and masked is not None
                    else {page: _SourcePage(body) for page, body in original_pages.items()})
    source = {page: item.text for page, item in page_sources.items()}
    text = original_quote.replace(_REDACTED, _MASK) if has_mask else original_quote
    trimmed = text.strip()
    normalized_quote = _normalize(trimmed)
    heads, feet = _repeated_edges(source)
    for page in _search_order(claimed, source):
        body = source[page]
        status: QuoteStatus | None = None
        if _literal_match(body, trimmed):
            status = "VERIFIED_NORMALIZED" if has_mask or trimmed != text else "VERIFIED_EXACT"
        elif _normalized_match(_normalize(body), normalized_quote):
            status = "VERIFIED_NORMALIZED"
        if status is not None:
            mapped = page_sources[page].mapped(page)
            normalized = _normalize_mapped(mapped)
            # Existing exact/normalized acceptance and page priority stay
            # unchanged. Metadata covers all strict occurrences on this page.
            candidates = {
                _project_span(normalized, start, end)
                for start, end in _strict_occurrences(normalized.text, normalized_quote)
            }
            candidates.update(
                _project_span(mapped, start, end)
                for start, end in _literal_occurrences(body, trimmed)
            )
            return _with_spans(
                status if page == claimed else "PAGE_CORRECTED", claimed, page, (page,), candidates,
            )
        next_page = page + 1
        crossing_match = (
            _cross_page_match(body, source[next_page], trimmed, heads, feet)
            if next_page in source else None
        )
        if crossing_match is not None:
            left, right, crossing = crossing_match
            left_mapped = left.mapped(page_sources[page].mapped(page))
            right_mapped = right.mapped(page_sources[next_page].mapped(next_page))
            combined = _MappedText(
                left_mapped.text + "\n" + right_mapped.text,
                left_mapped.origins + (None,) + right_mapped.origins,
            )
            normalized = _normalize_mapped(combined)
            candidates = {
                _project_span(normalized, start, end)
                for start, end in _strict_occurrences(normalized.text, normalized_quote, crossing)
            }
            return _with_spans(
                "VERIFIED_NORMALIZED" if page == claimed else "PAGE_CORRECTED",
                claimed, page, (page, next_page), candidates,
            )
    return QuoteVerification("NOT_VERIFIED", claimed)


def _figure_key(value: str) -> str:
    return _token_value(value).replace("\u2212", "-")


def _figures(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text)
    return tuple(_figure_key(m.group()) for m in _FIGURE.finditer(normalized))


def _decimal(value: str) -> Decimal:
    """Parse explicit decimal/grouped forms; refuse ambiguous single separators."""
    value = _figure_key(value)
    percentage = value.endswith("%")
    raw = value[:-1] if percentage else value
    sign = ""
    if raw.startswith(("-", "+")):
        sign, raw = raw[0], raw[1:]
    if "." in raw and "," in raw:
        decimal = "." if raw.rfind(".") > raw.rfind(",") else ","
        grouping = "," if decimal == "." else "."
        whole, fraction = raw.rsplit(decimal, 1)
        groups = whole.split(grouping)
        if not groups[0] or any(len(group) != 3 for group in groups[1:]):
            raise ValueError("ambiguous grouping")
        raw = "".join(groups) + "." + fraction
    elif "." in raw or "," in raw:
        delimiter = "." if "." in raw else ","
        groups = raw.split(delimiter)
        if len(groups) > 2:
            if not groups[0] or any(len(group) != 3 for group in groups[1:]):
                raise ValueError("ambiguous grouping")
            raw = "".join(groups)
        elif len(groups[1]) == 3 and groups[0] != "0":
            # 1.000/1,000 may be either a decimal or thousands. Don't guess.
            raise ValueError("ambiguous decimal")
        else:
            raw = ".".join(groups)
    result = Decimal(sign + raw)
    return result / Decimal(100) if percentage else result


def _evaluate_expression(expression: str, supported: set[str]) -> Decimal:
    """Tiny arithmetic grammar; no eval, names, exponentiation or code execution."""
    replacements: dict[str, str | int | None] = {
        "\u20ac": "", "$": "", "\u00a3": "", "\u2212": "-",
        "\u00d7": "*", "\u00f7": "/", "x": "*", "X": "*",
    }
    expression = expression.translate(str.maketrans(replacements))
    tokens = [m.group() for m in _CALC_TOKEN.finditer(expression)]
    if not tokens or len(tokens) > 100 or "".join("".join(t.split()) for t in tokens) != "".join(expression.split()):
        raise ValueError("unsupported calculation syntax")
    index = 0
    operations = 0

    def factor() -> Decimal:
        nonlocal index
        if index >= len(tokens):
            raise ValueError("missing operand")
        token = tokens[index]
        index += 1
        if token == "(":
            result = add()
            if index >= len(tokens) or tokens[index] != ")":
                raise ValueError("missing parenthesis")
            index += 1
            return result
        sign = ""
        if token in {"+", "-"}:
            sign = token
            if index >= len(tokens):
                raise ValueError("missing operand")
            token = tokens[index]
            index += 1
        key = _figure_key(sign + token)
        if key not in supported:
            raise ValueError("ungrounded operand")
        return _decimal(key)

    def multiply() -> Decimal:
        nonlocal index, operations
        value = factor()
        while index < len(tokens) and tokens[index] in {"*", "/"}:
            operator = tokens[index]
            index += 1
            operations += 1
            rhs = factor()
            value = value * rhs if operator == "*" else value / rhs
        return value

    def add() -> Decimal:
        nonlocal index, operations
        value = multiply()
        while index < len(tokens) and tokens[index] in {"+", "-"}:
            operator = tokens[index]
            index += 1
            operations += 1
            rhs = multiply()
            value = value + rhs if operator == "+" else value - rhs
        return value

    value = add()
    if index != len(tokens) or not operations or not value.is_finite():
        raise ValueError("not a supported arithmetic calculation")
    return value


def _figure_warnings(
    analysis: str, quotes: Sequence[QuoteLike], results: Sequence[QuoteVerification],
) -> tuple[FigureWarning, ...]:
    # An unverified quotation cannot ground an assertion either.
    supported = {
        figure for quote, result in zip(quotes, results, strict=True)
        if result.status != "NOT_VERIFIED" for figure in _figures(quote.text)
    }
    normalized = unicodedata.normalize("NFKC", analysis)
    for match in _EQUATION.finditer(normalized):
        try:
            with localcontext() as context:
                context.prec = 50
                right = _figure_key(match["right"])
                if _evaluate_expression(match["left"], supported) == _decimal(right):
                    supported.add(right)
        except (DecimalException, ValueError, RecursionError):
            continue
    return tuple(FigureWarning(figure) for figure in dict.fromkeys(_figures(normalized))
                 if figure not in supported)


def verify_finding(
    quotes: Sequence[QuoteLike],
    original_pages: Mapping[int, str],
    redactions: list[dict[str, Any]],
    *,
    analysis: str = "",
    original_document_text: str | None = None,
    page_offsets: Mapping[int, int] | None = None,
) -> FindingVerification:
    """Public WP4 entry point for WP3b; verify one finding without side effects.

    quotes: ordered objects exposing text (str) and page (1-based int).
    original_pages: physical page number -> original pre-N2 parser text.
    redactions: N2 raw detections with text, type, start and end (global
    half-open character offsets in the original document). Do not supply
    model-visible redacted page text as original_pages.

    Returns a FindingVerification with cross_check_status, one immutable
    QuoteVerification per input quote in the same order (status, claimed_page,
    actual_page, actual_pages, start, end, spans, ambiguous, occurrences),
    and independent numerical warnings. Offsets are zero-based, half-open
    in the original pre-N2 page text; start/end refer to the first span.
    Count distinct strict source spans in the selected page or page pair;
    return the earliest source span. The WP4 exact/normalized classification
    and page priority are unchanged, including mixed exact/normalized matches.
    For NOT_VERIFIED, actual_page/start/end are None, spans/actual_pages are
    empty, occurrences is zero and ambiguous is False.

    If page slices are not exactly joined by two newlines, WP3 must supply
    the exact N2 input and physical page start offsets. Invalid redaction
    provenance fails closed for masked quotes; other quotes remain verifiable.
    Empty citations never establish verification (including absence findings).
    VERIFIED is a lexical citation status, not a validation of analysis,
    contractual interpretation or evidence completeness.
    """
    if any(type(page) is not int or page < 1 or not isinstance(body, str)
           for page, body in original_pages.items()):
        raise ValueError("invalid physical page mapping")
    masked = (
        _masked_pages(original_pages, redactions, original_document_text, page_offsets)
        if any(_REDACTED in quote.text for quote in quotes) else None
    )
    results_list: list[QuoteVerification] = []
    for quote in quotes:
        try:
            results_list.append(_verify_quote(quote, original_pages, masked))
        except _ProvenanceError:
            # Never provide an invented span or a verified quote without one.
            results_list.append(QuoteVerification("NOT_VERIFIED", quote.page))
    results = tuple(results_list)
    verified = sum(result.status != "NOT_VERIFIED" for result in results)
    status: FindingStatus = "NOT_VERIFIED"
    if verified:
        status = "VERIFIED" if verified == len(results) else "PARTIAL"
    return FindingVerification(status, results, _figure_warnings(analysis, quotes, results))
