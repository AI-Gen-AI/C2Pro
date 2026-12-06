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
from collections.abc import Mapping, Sequence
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
class QuoteVerification:
    status: QuoteStatus
    claimed_page: int
    actual_page: int | None = None
    actual_pages: tuple[int, ...] = ()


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


def _token_value(token: str) -> str:
    # Whitespace before % is a formatting difference, not a value change.
    return token.replace(" ", "").replace("\t", "")


def _token_values(text: str) -> tuple[str, ...]:
    return tuple(_token_value(m.group()) for m in _TOKEN.finditer(text))


def _context_ok(tokens: Sequence[re.Match[str]], first: int, last: int) -> bool:
    """Reject omitted negations and exceptions in the same sentence.

    Commas, colons, semicolons and parentheses do not prove a change of
    proposition. Check both ends, with no arbitrary word-distance cutoff.
    This conservative lexical check is not a semantic/contractual analysis.
    """
    sentence_end = {".", "!", "?"}
    for token in reversed(tokens[:first]):
        value = token.group()
        if value in sentence_end:
            break
        if value.casefold() in _NEGATIONS:
            return False
    if tokens[last - 1].group() not in sentence_end:
        for token in tokens[last:]:
            value = token.group()
            if value in sentence_end:
                break
            if value.casefold() in _NEGATIONS:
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


def _literal_match(
    source: str, quote: str, crossing: tuple[int, int] | None = None,
) -> bool:
    if not quote:
        return False
    tokens = list(_TOKEN.finditer(source))
    start = source.find(quote)
    while start >= 0:
        if _span_matches(source, start, start + len(quote), quote, tokens, crossing):
            return True
        start = source.find(quote, start + 1)
    return False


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
) -> dict[int, str] | None:
    """Recreate only actual N2 REDACT spans; a literal placeholder is not a mask."""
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

    result: dict[int, str] = {}
    for page, body in pages.items():
        if not body:
            result[page] = ""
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
        result[page] = safe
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


def _strip_boundary(text: str, repeated: set[str], *, head: bool) -> str:
    lines = text.splitlines()
    for _ in range(2):
        while lines and not (lines[0] if head else lines[-1]).strip():
            lines.pop(0 if head else -1)
        if len(lines) <= 1:
            break
        edge = lines[0] if head else lines[-1]
        if _normalize(edge) not in repeated:
            break
        lines.pop(0 if head else -1)
    return "\n".join(lines)


def _cross_page_match(
    left: str, right: str, quote: str, heads: set[str], feet: set[str],
) -> bool:
    left = _strip_boundary(left, feet, head=False).rstrip()
    right = _strip_boundary(right, heads, head=True).lstrip()
    if not left or not right:
        return False
    combined = left + "\n" + right
    normalized = _normalize(combined)
    boundary = len(_normalize(left))
    if _DEHYPHENATE.search(left[-2:] + "\n" + right[:1]):
        boundary -= 1
        after_boundary = boundary
    else:
        after_boundary = boundary + 1
    return _normalized_match(normalized, _normalize(quote), (boundary, after_boundary))


def _search_order(page: int, pages: Mapping[int, str]) -> list[int]:
    # Claimed page, physical neighbours, then the rest ordered by distance.
    return sorted(pages, key=lambda number: (abs(number - page), number))


def _verify_quote(
    quote: QuoteLike,
    original_pages: Mapping[int, str],
    masked: Mapping[int, str] | None,
) -> QuoteVerification:
    claimed = quote.page
    original_quote = quote.text
    if not original_quote.strip() or _MASK in original_quote:
        return QuoteVerification("NOT_VERIFIED", claimed)
    has_mask = _REDACTED in original_quote
    if has_mask and masked is None:
        return QuoteVerification("NOT_VERIFIED", claimed)
    source = masked if has_mask and masked is not None else original_pages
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
            return QuoteVerification(
                status if page == claimed else "PAGE_CORRECTED", claimed, page, (page,),
            )
        next_page = page + 1
        if next_page in source and _cross_page_match(body, source[next_page], trimmed, heads, feet):
            return QuoteVerification(
                "VERIFIED_NORMALIZED" if page == claimed else "PAGE_CORRECTED",
                claimed, page, (page, next_page),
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
    actual_page, actual_pages), and independent numerical warnings. For an
    unverified quote, actual_page is None and actual_pages is empty; for a
    cross-page quote, actual_page is its first physical page.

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
    results = tuple(_verify_quote(quote, original_pages, masked) for quote in quotes)
    verified = sum(result.status != "NOT_VERIFIED" for result in results)
    status: FindingStatus = "NOT_VERIFIED"
    if verified:
        status = "VERIFIED" if verified == len(results) else "PARTIAL"
    return FindingVerification(status, results, _figure_warnings(analysis, quotes, results))
