"""#1126: deterministic contract-clause reading for Spanish and English clauses.

Spanish contracts (the product's main input) were read as ``OTHER`` because the classifier only knew
English substrings, and ``0,1%`` was read as ``1%`` because the decimal comma was not understood. A
penalty clause's daily rate and its cap were also stored as the same number. These tests pin the
intended behaviour for realistic Spanish EPC clauses and for their English equivalents (which already
worked and must not regress).

Percentages are fractions (``0.001`` is 0.1%), the unit the LEGAL evaluators already expect.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from src.coherence.models import Clause
from src.coherence.rules_engine.base import ApplicabilityState
from src.coherence.rules_engine.deterministic import PenaltyCapEvaluator
from src.core.tasks import ingestion_tasks
from src.core.tasks.ingestion_tasks import (
    _build_contract_clause_data,
    _contract_clause_coverage_omissions,
    _extract_contract_clauses,
    _infer_contract_clause_type,
)
from src.documents.domain.contract_clause_reader import extract_percentages, penalty_rate_and_cap
from src.documents.domain.models import ClauseType

ES_PENALTY = (
    "Penalizaciones. Por demora en la entrega de las obras se aplicará una penalización del "
    "0,1% diario del precio del contrato, con un tope del 10% del precio del contrato."
)
EN_PENALTY = "Liquidated damages for delay shall accrue at 0.1% per day, capped at 10% of the contract price."


def _data(text: str) -> dict:
    return _build_contract_clause_data(text, text)


# ── rate and cap, Spanish and English, comma and point ───────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        ES_PENALTY,
        EN_PENALTY,
        # decimal comma inside an English sentence, and the roles in the other order
        "Liquidated damages for delay: capped at 10% of the price, accruing at 0,1% per day.",
        "Penalización por demora: tope máximo del 10% y 0,1% por cada día de retraso.",
        "La demora se penalizará hasta un máximo del 10% del precio, a razón de un 0.1% al día.",
    ],
)
def test_daily_rate_and_cap_are_extracted_separately(text: str) -> None:
    data = _data(text)

    assert data["daily_penalty_pct"] == pytest.approx(0.001)
    assert data["penalty_cap_pct"] == pytest.approx(0.10)


def test_a_clause_with_only_a_daily_rate_does_not_invent_a_cap() -> None:
    data = _data(
        "Penalizaciones. El retraso en la entrega se penalizará con un 0,1% diario del precio del contrato."
    )

    assert data["daily_penalty_pct"] == pytest.approx(0.001)
    assert "penalty_cap_pct" not in data


def test_a_clause_with_only_a_cap_does_not_invent_a_daily_rate() -> None:
    data = _data(
        "Penalizaciones. La demora se penalizará con un tope del 10% del precio del contrato."
    )

    assert data["penalty_cap_pct"] == pytest.approx(0.10)
    assert "daily_penalty_pct" not in data


def test_an_unlabelled_percentage_is_not_guessed_as_rate_or_cap() -> None:
    data = _data("Penalty for delay of 5% of the contract price shall apply.")

    assert "daily_penalty_pct" not in data and "penalty_cap_pct" not in data


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0,1% diario", 0.001),
        ("0.1% per day", 0.001),
        ("un 10 % del precio", 0.10),
        ("2,5%", 0.025),
        ("0,125%", 0.00125),
        ("1.000,5%", 10.005),
        ("1,000.5%", 10.005),
        ("12.5 por ciento", 0.125),
    ],
)
def test_decimal_comma_and_point_are_read_by_context(text: str, expected: float) -> None:
    assert extract_percentages(text)[0].value == pytest.approx(expected)


# ── classification, Spanish and English ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # PENALTY
        ("Penalización por demora del 0,1% diario.", ClauseType.PENALTY),
        ("El retraso en la entrega se penalizará con un 0,1% diario.", ClauseType.PENALTY),
        ("PENALIZACIONES. Daños y perjuicios liquidados por retraso.", ClauseType.PENALTY),
        ("Penalty for delay shall apply.", ClauseType.PENALTY),
        ("Liquidated damages are payable by the Contractor.", ClauseType.PENALTY),
        # PAYMENT
        ("Los pagos se realizarán contra certificación mensual.", ClauseType.PAYMENT),
        ("La factura se abonará a 30 días desde su recepción.", ClauseType.PAYMENT),
        ("Payment shall be made against each certified invoice.", ClauseType.PAYMENT),
        # WARRANTY
        (
            "Garantía. El plazo de garantía será de 24 meses desde la recepción.",
            ClauseType.WARRANTY,
        ),
        ("El contratista responderá de los defectos y vicios ocultos.", ClauseType.WARRANTY),
        (
            "Responsabilidad. La responsabilidad total del contratista queda limitada al 100% del precio.",
            ClauseType.WARRANTY,
        ),
        ("The Contractor warrants the works against defects.", ClauseType.WARRANTY),
        ("Total liability is limited to the contract price.", ClauseType.WARRANTY),
        # SCOPE
        (
            "Alcance. El contrato comprende el suministro y montaje de los equipos.",
            ClauseType.SCOPE,
        ),
        (
            "Objeto. El contratista ejecutará las obras de urbanización descritas en el proyecto.",
            ClauseType.SCOPE,
        ),
        ("The scope includes all deliverables listed in Annex A.", ClauseType.SCOPE),
        # DELIVERY
        ("Plazo. El hito de entrega parcial será el 30 de junio de 2027.", ClauseType.DELIVERY),
        ("Hito 2: entrega del informe final antes del 1 de octubre.", ClauseType.DELIVERY),
        ("The milestone and the final deadline are set in the programme.", ClauseType.DELIVERY),
        # nothing recognisable
        ("Jurisdicción. Las partes se someten a los tribunales de Madrid.", ClauseType.OTHER),
        ("Governing law is the law of Spain.", ClauseType.OTHER),
    ],
)
def test_clause_type_is_inferred_in_spanish_and_english(text: str, expected: ClauseType) -> None:
    assert _infer_contract_clause_type(text) is expected


def test_accents_and_case_do_not_change_the_classification() -> None:
    assert _infer_contract_clause_type("GARANTÍA de 24 meses") is ClauseType.WARRANTY
    assert _infer_contract_clause_type("garantia de 24 meses") is ClauseType.WARRANTY


@pytest.mark.parametrize(
    "text", ["Frameworks and networks are described.", "El capital social asciende a 3.000 euros."]
)
def test_terms_match_whole_words_not_arbitrary_substrings(text: str) -> None:
    # "frameworks"/"networks" contain "works"; "capital" starts with "cap": neither is a clause type or a cap.
    assert _infer_contract_clause_type(text) is ClauseType.OTHER
    assert "penalty_cap_pct" not in _data(text)


# ── the point of the fix: the LEGAL penalty evaluator can now see Spanish clauses ─────────────────


def _clause(text: str) -> Clause:
    return Clause(id="c1", text=text, data=_data(text))


def test_spanish_penalty_clause_makes_the_legal_penalty_rule_applicable_and_clean() -> None:
    clause = _clause(ES_PENALTY)

    evaluator = PenaltyCapEvaluator()
    assert evaluator.applicability(clause) is ApplicabilityState.EVALUATED
    # 0.1% per day is the configured maximum and a 10% cap is under 15%: assessed, nothing to flag.
    assert evaluator.evaluate_v3(clause) is None


def test_spanish_excessive_penalty_is_flagged_with_the_right_numbers() -> None:
    clause = _clause(
        "Penalizaciones. Por demora se aplicará un 0,5% diario del precio, con un tope del 25% del precio."
    )

    signal = PenaltyCapEvaluator().evaluate_v3(clause)

    assert signal is not None
    assert clause.data["daily_penalty_pct"] == pytest.approx(0.005)
    assert clause.data["penalty_cap_pct"] == pytest.approx(0.25)


# ── review findings (independent review of this fix) ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        # a role term sits BETWEEN the two percentages: each term claims only its nearest number
        "La penalización diaria será del 0,1% y el tope del 10%.",
        "Daily penalty shall be 0.1% and the cap shall be 10%.",
        "Liquidated damages are not to exceed 10% and accrue at 0.1% per day.",
        "La demora se penalizará con 0,1% al día, no superará el 10% del precio.",
        "Penalización por demora: 0,1% diario, hasta un 10% del precio del contrato.",
    ],
)
def test_a_role_term_between_two_percentages_does_not_swap_the_roles(text: str) -> None:
    assert penalty_rate_and_cap(text) == (pytest.approx(0.001), pytest.approx(0.10))


@pytest.mark.parametrize(
    "text",
    [
        "Por demora, penalización de 0,1% diario. La responsabilidad total queda limitada al 100% del precio.",
        "Penalty for delay of 0.1% per day. Total liability shall not exceed 100% of the price.",
        "Por demora 0,1% diario. Retención del 5% de cada pago. Tope del 10%.",
        "Penalty for delay of 0.1% per day. Advance payment of 20% is repaid; maximum 10%.",
        # one sentence: "limited to" marks a liability limit, not a penalty cap
        "Por demora se aplicará 0,1% diario y la responsabilidad total queda limitada al 100% del precio.",
    ],
)
def test_a_liability_limit_or_retention_is_never_taken_for_the_penalty_cap(text: str) -> None:
    daily, cap = penalty_rate_and_cap(text)

    assert daily == pytest.approx(0.001)
    assert cap is None


def test_a_weekly_rate_is_not_a_daily_rate_and_the_cap_survives() -> None:
    daily, cap = penalty_rate_and_cap(
        "Liquidated damages: 0.5% per week, capped at 10% of the price."
    )

    assert daily is None
    assert cap == pytest.approx(0.10)


def test_an_unrelated_maximum_does_not_make_a_percentage_a_cap() -> None:
    daily, cap = penalty_rate_and_cap(
        "Penalización del 10% con un máximo de 90 días y un 0,1% diario."
    )

    assert daily == pytest.approx(0.001)
    assert cap is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10,5.5%", []),
        ("0.5.2%", []),
        ("1.000.000%", []),
        ("1.000%", [0.01]),  # documented: a lone mark in a percentage is the decimal mark
        ("5 per cent", [0.05]),
        ("10 por cien", [0.10]),
        ("10 percentage", []),
        ("entre el 5 y el 10%", [0.10]),
    ],
)
def test_percentage_tokens_are_validated(text: str, expected: list[float]) -> None:
    assert [m.value for m in extract_percentages(text)] == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Cláusula penal por incumplimiento de plazos.", ClauseType.PENALTY),
        ("Se aplicará una multa del 1% por incidencia.", ClauseType.PENALTY),
        ("Penalisation for late completion.", ClauseType.PENALTY),
        ("Prepayment of 20% is due on signature.", ClauseType.PAYMENT),
        ("El precio se abonará mediante certificaciones mensuales.", ClauseType.PAYMENT),
        ("Final completion and rescheduled milestones.", ClauseType.DELIVERY),
    ],
)
def test_classifier_keeps_the_english_inflections_the_old_substrings_covered(
    text: str, expected: ClauseType
) -> None:
    assert _infer_contract_clause_type(text) is expected


def test_priority_order_is_penalty_payment_warranty_scope_delivery() -> None:
    # A clause naming several things is typed by the first match in this order (unchanged order).
    assert _infer_contract_clause_type("Penalización y garantía de las obras") is ClauseType.PENALTY
    assert _infer_contract_clause_type("Pago de las obras") is ClauseType.PAYMENT
    assert _infer_contract_clause_type("Garantía de las obras") is ClauseType.WARRANTY
    # #1131: the clause's SUBJECT is the deadline, not the scope word it qualifies ("las obras"/"obras").
    assert _infer_contract_clause_type("El plazo de ejecución de las obras") is ClauseType.DELIVERY
    assert _infer_contract_clause_type("El plazo de ejecución") is ClauseType.DELIVERY


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # #1131: "El plazo de ejecución de las obras será de 18 meses" (the reported example).
        ("El plazo de ejecución de las obras será de 18 meses.", ClauseType.DELIVERY),
        (
            "PLAZO DE EJECUCIÓN DE LAS OBRAS: 18 meses desde el acta de replanteo.",
            ClauseType.DELIVERY,
        ),
        ("El plazo de entrega de las obras será de 18 meses.", ClauseType.DELIVERY),
        (
            "Fecha de finalización de las obras: 31 de diciembre de 2027.",
            ClauseType.DELIVERY,
        ),
    ],
)
def test_deadline_subject_wins_over_a_scope_word_in_the_same_clause(
    text: str, expected: ClauseType
) -> None:
    assert _infer_contract_clause_type(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The exception only applies once PENALTY/PAYMENT/WARRANTY have failed to match (#1131).
        (
            "Penalización por demora en el plazo de ejecución de las obras: 0,1% diario.",
            ClauseType.PENALTY,
        ),
        (
            "El pago se realizará al cumplirse el plazo de ejecución de las obras.",
            ClauseType.PAYMENT,
        ),
        (
            "Garantía. El plazo de ejecución de las obras no afecta al plazo de garantía.",
            ClauseType.WARRANTY,
        ),
    ],
)
def test_deadline_subject_phrase_does_not_override_penalty_payment_or_warranty(
    text: str, expected: ClauseType
) -> None:
    assert _infer_contract_clause_type(text) is expected


# Public tender wording from the independent review of #1616 (excerpts).
_QUALITY_DURING_TERM = (
    "Durante todo el plazo de ejecución, la adjudicataria deberá mantener los niveles de calidad del "
    "servicio objeto del contrato."
)
_STAFF_DURING_TERM = (
    "Deberá mantener, durante todo el plazo de ejecución del contrato, a la plantilla inicial adscrita al "
    "objeto del contrato."
)


@pytest.mark.parametrize(
    "text",
    [
        "Las obras tendrán un plazo de ejecución de 18 meses.",
        "El plazo total de ejecución de las obras será de 18 meses.",
        "El plazo máximo de ejecución de las obras será de ocho (8) meses.",
        "Se establece en dos meses (2) el plazo máximo de ejecución de las obras.",
        "Las obras deberán ser ejecutadas en el plazo máximo de ocho (8) meses.",
        "Plazo de ejecución de las obras",
        "4.2 Plazo de ejecución de las obras: según el programa de trabajos aprobado por la dirección.",
        "El plazo de ejecución de las\nobras será de 18 meses.",
        "Plazo. La fecha de finalización de las obras será el 30 de junio de 2027.",
    ],
)
def test_a_clause_that_sets_the_deadline_is_delivery(text: str) -> None:
    assert _infer_contract_clause_type(text) is ClauseType.DELIVERY


@pytest.mark.parametrize(
    "text",
    [
        _QUALITY_DURING_TERM,
        _STAFF_DURING_TERM,
        "El contratista entregará la documentación de las obras antes de la fecha de finalización.",
        "El plazo de ejecución no exime al contratista de conservar las obras en buen estado hasta su recepción.",
        "Durante el plazo de ejecución de 18 meses el contratista mantendrá la señalización de las obras.",
        "Objeto: ejecución de las obras, con un plazo de ejecución de 18 meses.",
        "The works include temporary access.",
        "The completion of the works is 30 June 2027.",
    ],
)
def test_a_clause_that_only_mentions_the_deadline_stays_scope(text: str) -> None:
    assert _infer_contract_clause_type(text) is ClauseType.SCOPE


@pytest.mark.parametrize("text", [_QUALITY_DURING_TERM, _STAFF_DURING_TERM])
def test_an_obligation_during_the_term_keeps_its_deliverables(text: str) -> None:
    data = _data(text)
    assert data["deliverables"]
    assert "status" not in data


def test_setting_a_deadline_does_not_stamp_a_status() -> None:
    assert "status" not in _data("Las obras tendrán un plazo de ejecución de 18 meses.")


def test_a_scope_clause_that_mentions_the_deadline_later_stays_scope() -> None:
    text = "Objeto del contrato: ejecución de las obras de urbanización. El plazo de ejecución será de 18 meses."
    assert _infer_contract_clause_type(text) is ClauseType.SCOPE


def test_a_real_scope_clause_without_a_deadline_subject_stays_scope() -> None:
    # No "plazo de ejecución"/"plazo de entrega"/"fecha de finalización" phrase: SCOPE is unaffected.
    assert (
        _infer_contract_clause_type(
            "Objeto. El contratista ejecutará las obras de urbanización descritas en el proyecto."
        )
        is ClauseType.SCOPE
    )
    assert _infer_contract_clause_type("Alcance de las obras.") is ClauseType.SCOPE


def test_spanish_delivery_clauses_do_not_become_at_risk() -> None:
    """Classifying 'plazo/hito/entrega' must not stamp status=at_risk (that manufactured TIME findings)."""
    assert "status" not in _data(
        "Plazo de ejecución: 18 meses desde la firma del acta de replanteo."
    )
    assert "status" not in _data("Hito 2: entrega del informe final antes del 1 de octubre.")


def test_english_delivery_clauses_keep_their_existing_at_risk_status() -> None:
    assert _data("The final deadline is 30 June 2027.")["status"] == "at_risk"


# ── follow-up to #1127: "por 100", euros per thousand (LCSP 193) and another period behind a figure ─────────
# Second review of #1127: the reader is safe but misses the usual Spanish wording. A figure that was not
# readable before (``N por 100``, ``X euros por cada 1.000 euros``) takes a role only when nothing suggests a
# threshold, another subject's figure or a cap relative to something else; when in doubt, no data.


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0,2 por 100 del precio", [0.002]),
        ("un 10 por 100.", [0.10]),
        ("el 5 por 100, y", [0.05]),
        ("0,2 por 100 diario", [0.002]),
        ("0,2 por 100 cada día", [0.002]),
        ("0,2 por 100 respecto del precio", [0.002]),
        # "por 100" that may start a quantity is not a percentage
        ("15 por 100 metros de retraso", []),
        ("20 por 1000 unidades", []),
        ("2 por 100.000 habitantes", []),
        ("5 por 100,5 euros", []),
        ("7 por 100-000", []),
        ("7 por 100/hora", []),
        ("7 por 100 de metros lineales", []),
        ("7 por 100 a 200 metros", []),
        ("7 por 100 y 3 metros", []),
        ("8 por 100 por m2", []),
    ],
)
def test_por_100_is_a_percentage_only_where_it_cannot_start_a_quantity(
    text: str, expected: list[float]
) -> None:
    assert [m.value for m in extract_percentages(text)] == pytest.approx(expected)


def test_a_por_100_that_may_be_a_quantity_holds_its_place_and_is_never_a_rate() -> None:
    # "0,2 por 100 a 5 por 100": the first figure is a range start, so the second must not look alone
    assert penalty_rate_and_cap("Penalidad diaria 0,2 por 100 a 5 por 100 de los pagos.") == (
        None,
        None,
    )
    assert penalty_rate_and_cap(
        "Penalidad de 2 por 100 por cada 100 metros de retraso por día"
    ) == (None, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "se le impondrá una penalidad del 0,2 por 100 del precio del contrato por cada día de retraso, "
            "con un límite del 10 por 100.",
            (0.002, 0.10),
        ),
        (
            "La penalidad por demora será del 0,10 por 100 diario del precio del contrato.",
            (0.001, None),
        ),
        ("Penalidad diaria del 0,2 por 100, y máximo del 10 por 100", (0.002, 0.10)),
        (
            "Por demora en la entrega, penalidad diaria de 0,1 por 100, con un máximo del 5 por 100.",
            (0.001, 0.05),
        ),
        (
            "Las penalidades por demora no excederán del 5 por 100 del importe del contrato.",
            (None, 0.05),
        ),
    ],
)
def test_usual_spanish_wording_with_por_100_gives_rate_and_cap(
    text: str, expected: tuple[float | None, float | None]
) -> None:
    daily, cap = penalty_rate_and_cap(text)

    assert daily == pytest.approx(expected[0])
    assert cap == pytest.approx(expected[1])


@pytest.mark.parametrize(
    "text",
    [
        # a threshold, said before the figure
        "Por cada día de retraso superior al 10 por 100 del plazo, penalidad de 600 euros.",
        "Si el retraso supera el 20 por 100 del plazo, penalidad diaria de 600 euros.",
        # another subject's figure next to it
        "Penalidad diaria del 2 por 100 de los pagos retenidos.",
        # a date, not a rate
        "La penalidad por demora será del 5 por 100 sobre el importe pendiente al día siguiente del vencimiento.",
        # a penalty for another breach: no delay in the sentence
        "Penalización por ausencia del jefe de obra: 1 por 100 diario del precio.",
        "Penalización por incumplimiento del parte diario: 1 por 100 del precio.",
        # a daily word that is the adjective of another noun
        "Si el parte diario no se entrega, la penalidad por demora será de 0,60 euros por cada 1.000 euros del precio.",
    ],
)
def test_a_por_100_or_ratio_that_is_not_the_daily_rate_is_not_read_as_one(text: str) -> None:
    assert penalty_rate_and_cap(text)[0] is None


@pytest.mark.parametrize(
    "text",
    [
        # a cap relative to progress or to something else than the price
        "Las penalidades por demora se aplicarán mientras el avance sea hasta el 30 por 100.",
        "Las penalidades por demora se aplicarán si el avance es de hasta el 30 por 100.",
        "Las penalidades por demora se aplicarán cuando el avance llegue hasta el 30 por 100.",
    ],
)
def test_a_por_100_next_to_progress_is_not_a_cap(text: str) -> None:
    assert penalty_rate_and_cap(text)[1] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Las penalidades diarias se aplicarán en la proporción de 0,60 euros por cada 1.000 euros del "
            "precio del contrato.",
            0.0006,
        ),
        (
            "Penalidad diaria de 0,60 euros por cada 1.000 euros del precio del contrato, IVA excluido.",
            0.0006,
        ),
        ("Penalidad de 0,60 euros por cada mil euros del precio por cada día de retraso.", 0.0006),
        ("Penalidad de 0,60 € por cada 1.000 € del precio por cada día de retraso.", 0.0006),
        ("Penalidad de 6 euros por cada 1.000 euros por día de demora, máximo del 10%.", 0.006),
    ],
)
def test_euros_per_thousand_is_a_daily_rate_when_it_is_explicitly_daily(
    text: str, expected: float
) -> None:
    assert penalty_rate_and_cap(text)[0] == pytest.approx(expected)


@pytest.mark.parametrize(
    "text",
    [
        # no per-day word
        "Las penalidades se aplicarán en la proporción de 0,60 euros por cada 1.000 euros del precio.",
        "Se abonarán 0,60 euros por cada 1.000 euros del precio.",
        # a different base is never rescaled
        "Penalidades diarias de 0,60 euros por cada 100 euros del precio.",
        # a fixed amount of money in the sentence, or a thousand-separated numerator
        "Penalidad de 600 euros por cada día de retraso y fianza de 4 euros por cada 1.000 euros del precio.",
        "Penalidad diaria de 1.200 euros por cada 1.000 euros del precio",
        # a cap word before the ratio, another period, another subject, no delay
        "La penalidad, con un máximo de 100 euros por cada 1.000 euros y diaria, se aplicará por demora.",
        "Penalidad diaria de 0,60 euros por cada 1.000 euros del precio del contrato por semana",
        "Penalidad diaria de 3 euros por cada 1.000 euros de interés.",
        "Penalidad por ausencia del jefe de obra: 0,40 euros por cada 1.000 euros por cada día de ausencia.",
    ],
)
def test_euros_per_thousand_is_never_read_as_a_rate_when_in_doubt(text: str) -> None:
    assert penalty_rate_and_cap(text)[0] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # a period right behind a figure hides it
        (
            "For each day of delay the Contractor shall pay a penalty of 0.5% per week.",
            (None, None),
        ),
        ("Por cada día de retraso se aplicará una penalización del 2% mensual.", (None, None)),
        ("Por cada día de retraso penalización del 2% por cada 7 días", (None, None)),
        ("Per each day of delay penalty of 2% per hour.", (None, None)),
        ("Penalidad del 0,1% por día, tope del 10% semanal.", (0.001, None)),
        ("Penalidad del 0,1% por día, que no excederá el 10% mensual.", (0.001, None)),
        # a period word that does not qualify the figure does not hide it
        ("Penalidad de 0,1% por día de retraso, desde el mes 3.", (0.001, None)),
        ("Penalidad diaria del 0,1% con tope del 10%, desde el año 2 del contrato.", (0.001, 0.10)),
        ("Penalty of 0.1% of the monthly invoice per day of delay", (0.001, None)),
        ("Delay penalty: 0.02% per day and 0.1% per week", (0.0002, None)),
        ("Liquidated damages: 0.5% per week, capped at 10% of the price.", (None, 0.10)),
    ],
)
def test_another_period_right_behind_a_figure_hides_it(
    text: str, expected: tuple[float | None, float | None]
) -> None:
    daily, cap = penalty_rate_and_cap(text)

    assert daily == pytest.approx(expected[0])
    assert cap == pytest.approx(expected[1])


@pytest.mark.parametrize(
    "text",
    [
        # each sentence is rejected by one guard only
        "Penalidad diaria de 0,60 euros por cada 1.000 euros del precio del contrato, más 500 euros por incumplimiento.",
        "Penalidad diaria de 0,60 euros por cada 1.000 euros del precio del contrato de obra, que se liquidará en "
        "las certificaciones y se revisará por semana.",
        "Penalidad por demora con tope de 5 euros por cada 1.000 euros por día.",
    ],
)
def test_each_ratio_guard_is_pinned_by_a_sentence_only_it_rejects(text: str) -> None:
    assert penalty_rate_and_cap(text)[0] is None


def test_a_cap_written_with_por_100_must_be_a_share_of_the_price() -> None:
    daily, cap = penalty_rate_and_cap(
        "Penalidad diaria de 0,1% con tope del 10 por 100 de los trabajos ejecutados."
    )

    assert daily == pytest.approx(0.001)
    assert cap is None


def test_plural_cap_verbs_are_read_like_the_singular_ones() -> None:
    # "no podrán superar" with the penalties as its own subject caps the penalties, exactly like the
    # singular. The plural form is not ambiguous on its own: what changes the reading is the subject.
    daily, cap = penalty_rate_and_cap(
        "Se aplicará una penalidad del 0,05% por día de demora. Las penalidades no podrán superar el 5% del precio."
    )

    assert daily == pytest.approx(0.0005)
    assert cap == pytest.approx(0.05)


def test_a_compound_subject_caps_both_together_and_is_not_the_penalty_cap() -> None:
    # "la penalidad ... y las retenciones no podrán superar el 5%" limits both together: the figure is not
    # this clause's penalty cap. The daily rate is unaffected and must survive.
    daily, cap = penalty_rate_and_cap(
        "La penalidad diaria del 0,1% y las retenciones no podrán superar el 5% del precio."
    )

    assert daily == pytest.approx(0.001)
    assert cap is None


def test_a_singular_cap_keeps_its_cap_even_next_to_another_subject() -> None:
    # The singular has one subject by construction, so a nearby "y" is not a compound cap subject.
    assert penalty_rate_and_cap("La penalidad diaria no podrá superar el 5% del precio.") == (None, 0.05)
    assert penalty_rate_and_cap("Las penalidades no podrán superar el 5% del precio.") == (None, 0.05)


def test_contract_coverage_detects_missing_middle_row() -> None:
    """A missing persistible row must not be reported as complete coverage."""
    text = (
        "1.- Primera obligación documentada con un importe de EUR 125000.\n\n"
        "2.- Segunda obligación sobre el cronograma y sus condiciones.\n\n"
        "3.- Tercera obligación con una fecha de entrega definida."
    )
    rows = ingestion_tasks._split_contract_clause_spans(text)
    assert len(rows) == 3
    omissions = _contract_clause_coverage_omissions(text, rows=[rows[0], rows[2]])
    assert len(omissions) == 1
    assert omissions[0]["kind"] == "contract_clause_uncovered_text"
    assert "2.- Segunda obligación" in text[
        int(omissions[0]["start_offset"]):int(omissions[0]["end_offset"])
    ]


def test_contract_coverage_rejects_corrupted_source_text_and_duplicate_span() -> None:
    """Offsets alone must not allow altered text or duplicate source evidence."""
    text = "1.- Obligación de pago y certificación con documentos justificativos."
    changed = _contract_clause_coverage_omissions(
        text, rows=[("1.- Obligación ALTERADA", 0, len(text))]
    )
    assert any(item["kind"] == "contract_clause_text_mismatch" for item in changed)

    overlap = _contract_clause_coverage_omissions(
        text,
        rows=[(text[:30], 0, 30), (text[15:], 15, len(text))],
    )
    assert any(item["kind"] == "contract_clause_duplicate_text" for item in overlap)


def test_real_clause_extraction_fails_closed_on_dropped_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulated row-loss in the actual splitter must prevent silent staging."""
    text = (
        "1.- Obligación inicial con alcance, precio y plazo verificables.\n\n"
        "2.- Obligación final con penalidad y garantías exigibles."
    )
    real_split = ingestion_tasks._split_contract_clause_rows

    def drop_final_clause(source: str) -> list[tuple[str, int, int, str | None, int]]:
        return real_split(source)[:-1]

    monkeypatch.setattr(ingestion_tasks, "_split_contract_clause_rows", drop_final_clause)
    with pytest.raises(ValueError, match="contract_clause_coverage_failed"):
        _extract_contract_clauses(
            document_id=UUID("00000000-0000-4000-8000-000000000001"),
            project_id=UUID("00000000-0000-4000-8000-000000000002"),
            tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
            parsed_text=text,
        )


def test_long_numbered_clause_keeps_every_non_whitespace_character_in_continuations() -> None:
    """Removing a continuation or restoring the 4,000-character truncation loses source evidence."""
    paragraphs = [
        f"Parágrafo sintético {index}: " + "obrigação contratual verificável " * 45
        for index in range(1, 6)
    ]
    text = "Cláusula 7.2 Preço e prazo\n\n" + "\n\n".join(paragraphs)

    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )

    assert len(clauses) > 1
    assert [clause.clause_code for clause in clauses] == [
        "7.2",
        *[f"7.2~{index}" for index in range(2, len(clauses) + 1)],
    ]
    assert all(len(clause.full_text or "") <= 4000 for clause in clauses)
    assert "".join("".join(clause.full_text or "" for clause in clauses).split()) == "".join(
        text.split()
    )
    assert all(
        text[clause.text_start_offset : clause.text_end_offset] == clause.full_text
        for clause in clauses
    )
    assert _contract_clause_coverage_omissions(text) == []


def test_short_prefix_is_joined_to_the_next_clause_row() -> None:
    """Dropping a sub-40-character prefix loses source text that a reviewer may need."""
    text = "Nota breve.\n\n" + "A obrigação contratual permanece aplicável. " * 3

    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )

    assert [clause.full_text for clause in clauses] == [text.strip()]


def test_portuguese_headings_split_and_preserve_their_source_codes() -> None:
    """Removing PT labels from the heading regex joins independent clauses into one row."""
    text = "\n".join(
        [
            "Artigo 1 Preço do Contrato",
            "O preço total do contrato é EUR 125000.",
            "Secção 2 Prazo de Execução",
            "A conclusão contratual ocorre em 30 de junho de 2028.",
            "Anexo 3 Garantias",
            "A garantia financeira permanece válida durante doze meses.",
        ]
    )

    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )

    assert [clause.clause_code for clause in clauses] == ["1", "2", "3"]

def test_short_structural_separator_preserves_following_numbered_clause_boundary() -> None:
    """A short heading cannot consume the first numbered clause's source identity."""
    text = (
        "Contrato sintético de obra con obligaciones documentales exigibles.\n\n"
        "ESTIPULACIONES\n\n"
        "1.- El proveedor entregará los trabajos con la documentación prevista. "
        "La dirección comprobará las evidencias contractuales.\n\n"
        "2.- El plazo máximo será de treinta días desde la orden de inicio. "
        "El retraso tendrá las consecuencias previstas en el contrato."
    )
    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )
    assert [c.clause_code for c in clauses if c.clause_code in {"1", "2"}] == [
        "1",
        "2",
    ]
    assert any(c.full_text.startswith("1.-") for c in clauses)
    assert any(c.full_text.startswith("2.-") for c in clauses)
    assert "".join("".join(c.full_text.split()) for c in clauses) == "".join(text.split())


def test_short_numbered_clause_is_not_merged_into_next_numbered_clause() -> None:
    """A short clause remains distinguishable from the next structural heading."""
    text = (
        "1.- Pago breve.\n\n"
        "2.- La parte contratante realizará la recepción y certificación de "
        "los trabajos conforme al calendario escrito y los anexos vigentes."
    )
    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )
    assert [c.clause_code for c in clauses] == ["1", "2"]
    assert "".join("".join(c.full_text.split()) for c in clauses) == "".join(text.split())

def test_short_final_numbered_clause_retains_its_source_code() -> None:
    """The tail merge cannot erase a short numbered clause's separate identity."""
    text = (
        "1.- La primera obligación incluye documentación, certificaciones y "
        "entregables contractuales según el calendario previsto.\n\n"
        "2.- Pago breve."
    )
    clauses = _extract_contract_clauses(
        document_id=UUID("00000000-0000-4000-8000-000000000001"),
        project_id=UUID("00000000-0000-4000-8000-000000000002"),
        tenant_id=UUID("00000000-0000-4000-8000-000000000003"),
        parsed_text=text,
    )
    assert [c.clause_code for c in clauses] == ["1", "2"]
    assert "".join("".join(c.full_text.split()) for c in clauses) == "".join(text.split())
