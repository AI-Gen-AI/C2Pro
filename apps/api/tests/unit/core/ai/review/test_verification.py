"""WP4: source-grounded verification on in-memory fictitious text."""
from unittest.mock import patch

import pytest

from src.core.ai.review.verification import QuoteInput, verify_finding


def _check(quote: str, body: str):
    return verify_finding([QuoteInput(quote, 1)], {1: body}, [])


def test_verbatim_and_normalized_citations():
    exact = _check("El plazo será de 30 días.", "Cláusula. El plazo será de 30 días.")
    assert exact.cross_check_status == "VERIFIED"
    assert exact.quotes[0].status == "VERIFIED_EXACT"
    assert exact.quotes[0].actual_pages == (1,)
    normalized = _check(
        'El “contratista” abonará el precio.',
        'El "contratista"  abonará\nel precio.',
    )
    assert normalized.quotes[0].status == "VERIFIED_NORMALIZED"


@pytest.mark.parametrize(("quote", "source"), [
    ("será", "no será"),
    ("no será", "será"),
    ("será pagado en treinta días", "no será pagado en treinta días"),
    ("se abonará el precio", "no se abonará el precio"),
    ("con garantía bancaria", "sin garantía bancaria"),
    ("sin garantía bancaria", "con garantía bancaria"),
    ("deberá pagar", "nunca deberá pagar"),
    ("El pago será inmediato", "El pago no será inmediato"),
    ("pago", "impago"),
    ("5", "15"),
    ("5", "5.2"),
    ("5%", "15%"),
    ("10,5", "10.5"),
    ("-5", "5"),
])
def test_negation_numbers_and_word_boundaries_never_verify(quote, source):
    result = _check(quote, source)
    assert result.quotes[0].status == "NOT_VERIFIED"
    assert result.cross_check_status == "NOT_VERIFIED"


def test_high_similarity_does_not_verify_changed_word():
    result = _check(
        "El contratista ejecutará todas las pruebas de aceptación definitivas.",
        "El contratista ejecutará todas las pruebas de aceptación provisionales.",
    )
    assert result.quotes[0].status == "NOT_VERIFIED"


def test_fuzzy_candidate_must_have_exact_tokens():
    source = "Cláusula: El plazo es de treinta días."
    quote = "El plazo es de treinta días."
    # A bad locator cannot change the lexical verification result.
    with patch("src.core.ai.review.verification.fuzz.partial_ratio_alignment") as locator:
        locator.return_value = type("Alignment", (), {
            "dest_start": source.index("El plazo"), "dest_end": len(source),
        })()
        result = _check(quote.replace("treinta", "veinte"), source)
    locator.assert_called()
    assert result.quotes[0].status == "NOT_VERIFIED"


def test_dehyphenation_typography_and_nfkc():
    result = _check(
        "La obligación del contratista será definitiva.",
        "La obliga-\nción del contratista será deﬁnitiva.",
    )
    assert result.quotes[0].status == "VERIFIED_NORMALIZED"
    assert _check("1020", "10-\n20").quotes[0].status == "NOT_VERIFIED"


@pytest.mark.parametrize(("claimed", "expected"), [(2, 3), (9, 3)])
def test_wrong_page_is_corrected(claimed, expected):
    result = verify_finding(
        [QuoteInput("La entrega será en mayo.", claimed)],
        {1: "Introducción.", 2: "Definiciones.", 3: "La entrega será en mayo.", 9: "Anexo."},
        [],
    )
    assert result.quotes[0].status == "PAGE_CORRECTED"
    assert result.quotes[0].actual_page == expected


def test_cross_page_with_repeated_header_and_footer():
    pages = {
        1: "Contrato ficticio\nLa garantía se mantendrá\nConfidencial",
        2: "Contrato ficticio\ndurante treinta días.\nConfidencial",
        3: "Contrato ficticio\nOtras condiciones.\nConfidencial",
    }
    text = "La garantía se mantendrá durante treinta días."
    result = verify_finding([QuoteInput(text, 1)], pages, [])
    assert result.quotes[0].status == "VERIFIED_NORMALIZED"
    assert result.quotes[0].actual_pages == (1, 2)
    corrected = verify_finding([QuoteInput(text, 2)], pages, [])
    assert corrected.quotes[0].status == "PAGE_CORRECTED"
    assert corrected.quotes[0].actual_page == 1


def test_cross_page_dehyphenation():
    pages = {1: "La obliga-", 2: "ción será exigible."}
    result = verify_finding([QuoteInput("La obligación será exigible.", 1)], pages, [])
    assert result.quotes[0].status == "VERIFIED_NORMALIZED"
    assert result.quotes[0].actual_pages == (1, 2)


def test_nonconsecutive_pages_cannot_be_joined():
    result = verify_finding(
        [QuoteInput("La garantía será exigible.", 1)],
        {1: "La garantía", 3: "será exigible."},
        [],
    )
    assert result.quotes[0].status == "NOT_VERIFIED"


def _redaction(text: str, value: str, kind: str = "EMAIL") -> dict:
    start = text.index(value)
    return {"text": value, "type": kind, "start": start, "end": start + len(value)}


def test_redacted_quote_must_cover_exact_n2_span():
    source = "Enviar a qa@example.invalid antes del lunes."
    redactions = [_redaction(source, "qa@example.invalid")]
    result = verify_finding(
        [QuoteInput("Enviar a [REDACTED] antes del lunes.", 1)],
        {1: source}, redactions,
    )
    assert result.quotes[0].status == "VERIFIED_NORMALIZED"
    assert result.cross_check_status == "VERIFIED"
    assert "qa@example.invalid" not in repr(result)
    wrong = verify_finding(
        [QuoteInput("Enviar a [REDACTED] del lunes.", 1)],
        {1: source}, redactions,
    )
    assert wrong.quotes[0].status == "NOT_VERIFIED"
    too_many = verify_finding(
        [QuoteInput("Enviar a [REDACTED] [REDACTED] antes del lunes.", 1)],
        {1: source}, redactions,
    )
    assert too_many.quotes[0].status == "NOT_VERIFIED"


def test_redacted_quote_with_global_page_offsets_and_overlapping_detections():
    pages = {1: "Introducción.", 4: "Enviar a qa@example.invalid antes del lunes."}
    original = pages[1] + "\n\nPágina omitida\n\n" + pages[4]
    redactions = [
        _redaction(original, "qa@example.invalid"),
        _redaction(original, "example.invalid"),
    ]
    quote = QuoteInput("Enviar a [REDACTED] antes del lunes.", 4)
    result = verify_finding(
        [quote], pages, redactions,
        original_document_text=original, page_offsets={1: 0, 4: original.index(pages[4])},
    )
    assert result.quotes[0].status == "VERIFIED_NORMALIZED"
    assert verify_finding([quote], pages, redactions).quotes[0].status == "NOT_VERIFIED"


def test_redaction_marker_in_original_is_not_a_wildcard():
    result = verify_finding(
        [QuoteInput("Enviar a [REDACTED] antes del lunes.", 1)],
        {1: "Enviar a [REDACTED] antes del lunes."}, [],
    )
    assert result.quotes[0].status == "NOT_VERIFIED"


def test_incorrect_redaction_text_fails_closed_only_for_masked_citations():
    source = "Enviar a qa@example.invalid antes del lunes."
    bad = _redaction(source, "qa@example.invalid")
    bad["text"] = "other@example.invalid"
    result = verify_finding(
        [QuoteInput("Enviar a [REDACTED] antes del lunes.", 1),
         QuoteInput("antes del lunes.", 1)],
        {1: source}, [bad],
    )
    assert result.cross_check_status == "PARTIAL"
    assert [quote.status for quote in result.quotes] == ["NOT_VERIFIED", "VERIFIED_EXACT"]


def test_finding_partial_and_empty():
    result = verify_finding(
        [QuoteInput("El precio es fijo.", 1), QuoteInput("El pago es semanal.", 1)],
        {1: "El precio es fijo."}, [],
    )
    assert result.cross_check_status == "PARTIAL"
    assert verify_finding([], {1: "Contrato."}, []).cross_check_status == "NOT_VERIFIED"


def test_figures_and_grounded_calculation_are_warnings_not_rejections():
    result = verify_finding(
        [QuoteInput("El precio es 100 y la retención es 10%.", 1)],
        {1: "El precio es 100 y la retención es 10%."}, [],
        analysis="100 × 10% = 10. El coste adicional sería 25.",
    )
    assert result.cross_check_status == "VERIFIED"
    assert [(item.code, item.figure) for item in result.warnings] == [
        ("UNSUPPORTED_FIGURE", "25"),
    ]


def test_unsupported_operand_or_wrong_result_cannot_ground_figure():
    result = verify_finding(
        [QuoteInput("El precio es 100.", 1)], {1: "El precio es 100."}, [],
        analysis="100 × 20% = 20. 100 + 100 = 250.",
    )
    assert {warning.figure for warning in result.warnings} == {"20%", "20", "250"}
    assert result.cross_check_status == "VERIFIED"


def test_number_in_unverified_quote_is_not_support():
    result = verify_finding(
        [QuoteInput("El plazo es 50 días.", 1)], {1: "El plazo es 30 días."}, [],
        analysis="El plazo es 50 días.",
    )
    assert {warning.figure for warning in result.warnings} == {"50"}


@pytest.mark.parametrize(("quote", "source"), [
    ("obligación de pagar", "no tendrá en ningún caso obligación de pagar"),
    ("deberá pagar", "El cliente no, en ningún caso, deberá pagar."),
    ("deberá pagar", "El cliente no deberá, tras la aceptación, cumplir ni deberá pagar."),
    ("deberá pagar", "El contratista no está obligado: deberá pagar solo si lo acepta."),
    ("deberá pagar", "El cliente deberá pagar, salvo autorización escrita."),
    ("deberá pagar", "El cliente deberá pagar; excepto en caso de fuerza mayor."),
    ("deberá pagar", "El cliente deberá pagar (sin intereses)."),
    ("pagar el precio", "No procederá en ningún supuesto de este contrato pagar el precio."),
    ("shall pay", "The client shall not, under any circumstances, agree to shall pay."),
])
def test_omitted_negation_or_exception_across_sentence_context(quote, source):
    result = _check(quote, source)
    assert result.quotes[0].status == "NOT_VERIFIED"
    assert result.cross_check_status == "NOT_VERIFIED"


@pytest.mark.parametrize(("quote", "source"), [
    ("no tendrá en ningún caso obligación de pagar", "no tendrá en ningún caso obligación de pagar"),
    ("El cliente deberá pagar, salvo autorización escrita.",
     "El cliente deberá pagar, salvo autorización escrita."),
    ("El precio es fijo.", "No hay revisión. El precio es fijo. No hay descuentos."),
    ("El precio es fijo", "El precio es fijo. No hay descuentos."),
])
def test_complete_negative_clause_or_independent_sentence_remains_verifiable(quote, source):
    result = _check(quote, source)
    assert result.quotes[0].status == "VERIFIED_EXACT"


@pytest.mark.parametrize("critical_edge", ["sin intereses", "5%"])
def test_repeated_substantive_edge_cannot_disappear_in_cross_page_quote(critical_edge):
    pages = {
        1: f"Contrato ficticio\nPrimera disposición.\nEl cliente abonará\n{critical_edge}\nConfidencial",
        2: f"Contrato ficticio\nel precio.\nSegunda disposición.\n{critical_edge}\nConfidencial",
        3: f"Contrato ficticio\nOtro contenido.\nTercera disposición.\n{critical_edge}\nConfidencial",
    }
    result = verify_finding([QuoteInput("El cliente abonará el precio.", 1)], pages, [])
    assert result.quotes[0].status == "NOT_VERIFIED"
    full = verify_finding([QuoteInput(f"El cliente abonará {critical_edge} el precio.", 1)], pages, [])
    assert full.quotes[0].status == "VERIFIED_NORMALIZED"
    assert full.quotes[0].actual_pages == (1, 2)


def test_wrong_global_offsets_never_authorize_redaction():
    source = "Enviar a qa@example.invalid antes del lunes."
    document = "Prólogo.\n\n" + source
    result = verify_finding(
        [QuoteInput("Enviar a [REDACTED] antes del lunes.", 2)],
        {2: source}, [_redaction(document, "qa@example.invalid")],
        original_document_text=document, page_offsets={2: 0},
    )
    assert result.quotes[0].status == "NOT_VERIFIED"


def test_invalid_redaction_type_and_out_of_bounds_do_not_verify():
    source = "Enviar a qa@example.invalid antes del lunes."
    quote = QuoteInput("Enviar a [REDACTED] antes del lunes.", 1)
    invalid_type = _redaction(source, "qa@example.invalid", "UNKNOWN")
    invalid_end = _redaction(source, "qa@example.invalid")
    invalid_end["end"] = len(source) + 1
    for bad in (invalid_type, invalid_end):
        assert verify_finding([quote], {1: source}, [bad]).quotes[0].status == "NOT_VERIFIED"


def test_division_by_zero_and_ambiguous_decimals_cannot_support_results():
    source = "Importes de referencia: 100, 0 y 1.000."
    result = verify_finding(
        [QuoteInput(source, 1)], {1: source}, [],
        analysis="100 / 0 = 8. 1.000 + 100 = 1100.",
    )
    assert result.cross_check_status == "VERIFIED"
    assert {warning.figure for warning in result.warnings} == {"8", "1100"}


def test_public_wp3b_contract_preserves_order_pages_and_status():
    from dataclasses import dataclass

    from src.core.ai.review import verification

    @dataclass(frozen=True)
    class ConsumerQuote:
        text: str
        page: int
        clause_ref: str | None = None

    assert "verify_finding" in verification.__all__
    pages = {
        1: "Introducción.",
        2: "El precio es fijo.",
        3: "La entrega tendrá lugar en mayo.",
    }
    result = verification.verify_finding(
        [
            ConsumerQuote("La entrega tendrá lugar en mayo.", 1, "3.1"),
            ConsumerQuote("El precio es fijo.", 2),
            ConsumerQuote("El anticipo es obligatorio.", 3),
        ],
        pages,
        [],
    )
    assert isinstance(result, verification.FindingVerification)
    assert result.cross_check_status == "PARTIAL"
    assert [
        (quote.status, quote.claimed_page, quote.actual_page, quote.actual_pages)
        for quote in result.quotes
    ] == [
        ("PAGE_CORRECTED", 1, 3, (3,)),
        ("VERIFIED_EXACT", 2, 2, (2,)),
        ("NOT_VERIFIED", 3, None, ()),
    ]
    assert result.warnings == ()


# --- Clause scope of the negation guard (Gate0-R1 false negatives, #1342) ---
_LIST_PAGE = (
    "2.2  Without limiting Clause 2.1, the Works include:\n"
    "(c)  civil works, including site preparation, grading, piling, internal roads, drainage, trenching and\n"
    "perimeter fencing;\n"
    "(d)  the on-site 30/132 kV substation and the grid connection works up to the connection point\n"
    "designated by the Grid Operator;\n"
)
_DEFINITIONS_PAGE = (
    "1.1  In this Contract the following words and expressions shall have the meanings stated below, except\n"
    "where the context requires otherwise:\n"
    '"Applicable Laws" means all laws, regulations, codes, permits and binding requirements of any\n'
    "competent authority in force in Spain from time to time and applicable to the Works.\n"
)


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        (_LIST_PAGE, "(c)  civil works, including site preparation, grading, piling, internal roads, drainage, "
                     "trenching and\n\nperimeter fencing;"),
        (_LIST_PAGE, "(d)  the on-site 30/132 kV substation and the grid connection works up to the connection "
                     "point\n\ndesignated by the Grid Operator;"),
        (_DEFINITIONS_PAGE, '"Applicable Laws" means all laws, regulations, codes, permits and binding requirements '
                            "of any\n\ncompetent authority in force in Spain from time to time and applicable to the Works."),
    ],
)
def test_negation_in_lead_in_does_not_reject_list_items_or_definitions(page: str, quote: str) -> None:
    result = verify_finding([QuoteInput(quote, 3)], {3: page}, [])
    assert result.quotes[0].status in {"VERIFIED_EXACT", "VERIFIED_NORMALIZED"}


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        ("El cliente deberá pagar; excepto en caso de fuerza mayor.", "deberá pagar"),
        ("El contratista no está obligado: deberá pagar solo si lo acepta.", "deberá pagar"),
        (
            "The Contractor shall, except as provided in Clause 9, be liable for the delay.",
            "be liable for the delay",
        ),
        # G5 counterexamples on #1378: subordinate items and negated lead-ins.
        (
            "(a) The Contractor shall not: (i) recover standby costs from the Employer; "
            "(ii) claim loss of profit.",
            "recover standby costs from the Employer",
        ),
        (
            "(a) The Contractor shall be entitled to recover standby costs; (i) except where "
            "the delay was caused by the Contractor; (ii) subject to prior notice.",
            "The Contractor shall be entitled to recover standby costs",
        ),
        (
            "(a) The Contractor shall pay the standby charge; (i) no payment shall be due if "
            "the equipment is unavailable.",
            "The Contractor shall pay the standby charge",
        ),
        (
            '(a) The Employer does not accept the following undertaking: "The Employer shall '
            'reimburse all costs incurred."',
            "The Employer shall reimburse all costs incurred.",
        ),
        (
            "The Works include: (a) roads; (b) fencing, but the Contractor shall not: "
            "(i) build the substation; (ii) connect to the grid.",
            "connect to the grid",
        ),
        (
            "Without limiting Clause 2.1, the Contractor shall not: (a) suspend the Works; "
            "(b) assign this Contract.",
            "assign this Contract",
        ),
        # G5 re-audit of 7b737bd6c: consecutive markers that are not siblings,
        # a nested list without its own colon, formulas used as real negations.
        (
            "The payment terms are: (h) the Contractor may recover standby costs subject to the "
            "following restriction: (i) no payment shall be due when equipment is unavailable.",
            "the Contractor may recover standby costs",
        ),
        (
            "The terms are: (i) the Contractor may recover standby costs subject to the following: "
            "(ii) no payment shall be due when equipment is unavailable.",
            "the Contractor may recover standby costs",
        ),
        (
            "The terms are: (a) x; (b) y; (c) z; (d) w; (e) v; (f) u; (g) t; (h) the Contractor may "
            "recover standby costs; (i) no payment shall be due when equipment is unavailable.",
            "the Contractor may recover standby costs",
        ),
        (
            "The obligations are: (a) the Contractor shall not do the following (i) suspend the Works; "
            "(ii) assign this Contract.",
            "assign this Contract",
        ),
        (
            "The Contractor shall perform the Works without limiting its responsibility to the contract price.",
            "limiting its responsibility to the contract price",
        ),
        (
            "The Contractor shall perform the Works without limiting its responsibility to the contract price.",
            "its responsibility to the contract price",
        ),
        ("El contratista responde sin limitación de responsabilidad por daños.", "limitación de responsabilidad por daños"),
        ("El contratista responde sin limitación de responsabilidad por daños.", "de responsabilidad por daños"),
        (
            "Including without limitation the Plant, the Employer shall not pay for the spares.",
            "the Employer shall pay for the spares",
        ),
    ],
)
def test_negation_governing_or_following_the_item_still_rejects(page: str, quote: str) -> None:
    assert verify_finding([QuoteInput(quote, 1)], {1: page}, []).quotes[0].status == "NOT_VERIFIED"


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        (
            "The Works include: (a) roads; (b) fencing; (c) drainage; (d) lighting; (e) signs; (f) gates; "
            "(g) paths; (h) cabins; (i) the security system, not including cameras; (j) the weather station.",
            "(j) the weather station.",
        ),
        (
            "The obligations are: (i) not to suspend the Works; (ii) to assign the warranties; (iii) to insure.",
            "(ii) to assign the warranties;",
        ),
        (
            "1.1  Unless the context otherwise requires, the following definitions apply. "
            '"Plant" means the solar plant, including without limitation the inverters.',
            '"Plant" means the solar plant, including without limitation the inverters.',
        ),
    ],
)
def test_demonstrable_independent_items_and_closed_formulas_verify(page: str, quote: str) -> None:
    assert verify_finding([QuoteInput(quote, 1)], {1: page}, []).quotes[0].status in {
        "VERIFIED_EXACT",
        "VERIFIED_NORMALIZED",
    }


def test_independent_sibling_negation_does_not_reject_other_items() -> None:
    page = "The Works include: (a) roads, not including paving; (b) perimeter fencing; (c) drainage."
    result = verify_finding([QuoteInput("(b) perimeter fencing;", 1)], {1: page}, [])
    assert result.quotes[0].status in {"VERIFIED_EXACT", "VERIFIED_NORMALIZED"}
