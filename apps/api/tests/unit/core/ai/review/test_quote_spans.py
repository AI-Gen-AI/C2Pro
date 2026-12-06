"""WP4.1: original offsets and ambiguity, without changing WP4 acceptance."""
import unicodedata

import pytest

from src.core.ai.review.verification import QuoteInput, QuoteSpan, verify_finding


def _one(quote: str, pages: dict[int, str], page: int = 1):
    return verify_finding([QuoteInput(quote, page)], pages, []).quotes[0]


def test_exact_original_half_open_offsets_and_corrected_page():
    body = "Introducción 🙂.\nEl precio es fijo.\nAnexo."
    quote = "El precio es fijo."
    start = body.index(quote)
    result = _one(quote, {1: "Introducción.", 3: body})
    assert result.status == "PAGE_CORRECTED"
    assert result.actual_page == 3
    assert (result.start, result.end) == (start, start + len(quote))
    assert result.spans == (QuoteSpan(3, start, start + len(quote)),)
    assert body[result.start:result.end] == quote
    assert result.occurrences == 1
    assert not result.ambiguous


def test_offset_zero_and_exclusive_end():
    quote = "El precio es fijo."
    result = _one(quote, {1: quote})
    assert result.status == "VERIFIED_EXACT"
    assert (result.start, result.end) == (0, len(quote))
    assert result.spans == (QuoteSpan(1, 0, len(quote)),)


def test_normalized_unicode_dehyphenation_and_whitespace_offsets():
    original = "La obliga-\r\nción sera\u0301 deﬁnitiva."
    body = "Cláusula.\n" + original + "\nOtras condiciones."
    quote = "La obligación será definitiva."
    result = _one(quote, {1: body})
    start = body.index(original)
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.spans == (QuoteSpan(1, start, start + len(original)),)
    assert body[result.start:result.end] == original
    assert result.occurrences == 1


@pytest.mark.parametrize(("original", "quote"), [
    ("Cafe\u0301", "Café"),
    ("ﬁnal", "final"),
    ("\u1100\u1161", "\uac00"),
    ("A\u0301\u0327", unicodedata.normalize("NFKC", "A\u0301\u0327")),
    ("El “precio”", 'El "precio"'),
    ("10\u00a0%", "10 %"),
])
def test_normalization_provenance(original, quote):
    body = f"Anexo.\n{original}.\nFin."
    result = _one(quote, {1: body})
    start = body.index(original)
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.spans == (QuoteSpan(1, start, start + len(original)),)


def test_cross_page_spans_exclude_repeated_headers_and_footers():
    left = "La garantía se mantendrá"
    right = "durante treinta días."
    pages = {
        1: f"Contrato ficticio\r\n{left}\r\nConfidencial",
        2: f"Contrato ficticio\r\n{right}\r\nConfidencial",
        3: "Contrato ficticio\r\nOtras condiciones.\r\nConfidencial",
    }
    result = _one(f"{left} {right}", pages)
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.actual_pages == (1, 2)
    assert len(result.spans) == 2
    assert [pages[s.page][s.start:s.end] for s in result.spans] == [left, right]
    assert (result.start, result.end) == (result.spans[0].start, result.spans[0].end)
    assert result.occurrences == 1
    assert not result.ambiguous


def test_cross_page_dehyphenation_includes_source_hyphen():
    pages = {1: "Anexo.\nLa obliga-", 2: "ción será exigible.\nFin."}
    result = _one("La obligación será exigible.", pages)
    assert result.status == "VERIFIED_NORMALIZED"
    assert [pages[s.page][s.start:s.end] for s in result.spans] == [
        "La obliga-", "ción será exigible.",
    ]


def test_ambiguous_first_strict_occurrence_on_selected_page():
    quote = "El precio es fijo."
    body = f"Anexo.\n{quote}\n{quote}"
    result = _one(quote, {1: body, 2: quote})
    start = body.index(quote)
    assert result.status == "VERIFIED_EXACT"
    assert result.spans == (QuoteSpan(1, start, start + len(quote)),)
    assert result.occurrences == 2
    assert result.ambiguous


def test_mixed_normalized_and_exact_first_original_occurrence():
    quote = "El precio es fijo."
    first = "El precio  es fijo."
    body = f"{first}\n{quote}"
    result = _one(quote, {1: body})
    # Preserve WP4 page-level exact-first status; locate the first actual
    # strict match and surface ambiguity even when its spelling is normalized.
    assert result.status == "VERIFIED_EXACT"
    assert result.spans == (QuoteSpan(1, 0, len(first)),)
    assert result.occurrences == 2
    assert result.ambiguous


def test_ambiguous_normalized_and_excluded_negation():
    quote = "obligación de pagar"
    body = "No tendrá obligación de pagar. Existe obligación  de pagar. Existe obligación de pagar."
    result = _one(quote, {1: body})
    first = "obligación  de pagar"
    start = body.index(first)
    assert result.status == "VERIFIED_EXACT"
    assert result.spans == (QuoteSpan(1, start, start + len(first)),)
    assert result.occurrences == 2
    assert result.ambiguous


def test_nfkc_expansion_deduplicates_same_source_character():
    body = "Anexo…"
    result = _one(".", {1: body})
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.spans == (QuoteSpan(1, len(body) - 1, len(body)),)
    assert result.occurrences == 1
    assert not result.ambiguous


def test_redacted_source_offsets_after_and_across_masks():
    body = "Enviar a qa@example.invalid y a legal@example.invalid antes del lunes."
    document = "Prólogo.\n\n" + body
    start_page = document.index(body)
    redactions = []
    for value in ("qa@example.invalid", "legal@example.invalid"):
        start = document.index(value)
        redactions.append({"text": value, "type": "EMAIL", "start": start, "end": start + len(value)})
    quote = "a [REDACTED] antes del lunes."
    result = verify_finding(
        [QuoteInput(quote, 4)], {4: body}, redactions,
        original_document_text=document, page_offsets={4: start_page},
    ).quotes[0]
    start = body.index("a legal@")
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.spans == (QuoteSpan(4, start, len(body)),)
    assert result.occurrences == 1
    assert "legal@example.invalid" not in repr(result)
    assert "qa@example.invalid" not in repr(result)


def test_cross_page_mask_and_original_spans():
    left = "Enviar a qa@example.invalid"
    right = "antes del lunes."
    pages = {1: left, 2: right}
    start = left.index("qa@")
    result = verify_finding(
        [QuoteInput("Enviar a [REDACTED] antes del lunes.", 1)],
        pages, [{"text": left[start:], "type": "EMAIL", "start": start, "end": len(left)}],
    ).quotes[0]
    assert result.status == "VERIFIED_NORMALIZED"
    assert result.spans == (QuoteSpan(1, 0, len(left)), QuoteSpan(2, 0, len(right)))
    assert result.occurrences == 1
    assert "qa@example.invalid" not in repr(result)


def test_not_verified_has_no_offsets_or_occurrences():
    result = _one("obligación de pagar", {1: "No tendrá obligación de pagar."})
    assert result.status == "NOT_VERIFIED"
    assert result.actual_page is None
    assert result.actual_pages == ()
    assert result.start is None and result.end is None
    assert result.spans == ()
    assert result.occurrences == 0
    assert not result.ambiguous


def test_preserve_existing_fuzzy_cutoff_for_short_percentage_quote():
    result = _one("10%", {1: "Anexo. 10\u00a0%. Fin."})
    assert result.status == "NOT_VERIFIED"
    assert result.spans == ()
    assert result.occurrences == 0
