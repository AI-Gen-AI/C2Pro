from datetime import date, timedelta

import pytest

from src.alerts.domain.contract_deadline import (
    deadline_severity,
    extract_deadline_candidates,
)
from src.alerts.domain.enums import AlertSeverity

AS_OF = date(2027, 3, 1)


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (31, "low"),
        (30, "medium"),
        (8, "medium"),
        (7, "high"),
        (1, "high"),
        (0, "critical"),
        (-1, "critical"),
    ],
)
def test_threshold_boundaries(days, expected):
    assert deadline_severity(AS_OF + timedelta(days=days), AS_OF) == AlertSeverity(expected)


def test_severity_without_contractual_date_is_unavailable():
    assert deadline_severity(None, AS_OF) is None


@pytest.mark.parametrize(
    "clause",
    [
        "Entrega a más tardar el 14 de marzo de 2027.",
        "Delivery due March 14, 2027.",
        "Delivery due 14 March 2027.",
        "Delivery due 2027-03-14.",
    ],
)
def test_bilingual_explicit_date(clause):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due == date(2027, 3, 14)
    assert clause[candidate.start : candidate.end] == candidate.quote


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("The Contractor shall achieve Completion by 30 June 2027", date(2027, 6, 30)),
        ("The contractual completion date is June 30, 2027.", date(2027, 6, 30)),
        ("Date of Completion: June 30, 2027.", date(2027, 6, 30)),
        ("Fecha de finalización: 30/06/2027", date(2027, 6, 30)),
        ("9.2.1  Fecha de finalización: 30/06/2027", date(2027, 6, 30)),
        ("Las obras deberán finalizar el 30 de junio de 2027.", date(2027, 6, 30)),
        ("The works shall be completed by June 30, 2027.", date(2027, 6, 30)),
        ("La fecha contractual de finalización se fija en el 03/04/2027.", date(2027, 4, 3)),
        ("Fecha de finalización contractual: 30 de junio de 2027.", date(2027, 6, 30)),
    ],
)
def test_contractual_completion_declaration(declaration, expected):
    source = f"Introducción.  {declaration}  \n"
    (candidate,) = extract_deadline_candidates(source)
    assert candidate.due == expected
    assert candidate.unresolved_reason is None
    assert source[candidate.start : candidate.end] == candidate.quote == declaration


@pytest.mark.parametrize(
    "clause",
    [
        "Estimated completion date: June 30, 2027.",
        "Actual completion date: June 30, 2027.",
        "The completion date is not June 30, 2027.",
        "The completion date is documented in the report of June 30, 2027.",
        "The completion date is 03/04/2027.",
        "Reunión de seguimiento: 30/06/2027.",
        "Fecha de finalización: pendiente del informe de entrega del 30/06/2027.",
    ],
)
def test_completion_mentions_or_unlocalized_dates_do_not_create_deadlines(clause):
    assert extract_deadline_candidates(clause) == ()


@pytest.mark.parametrize(
    "clause",
    [
        "The warranty shall expire by June 30, 2027.",
        "Warranty completion date: June 30, 2027.",
        "13.4  Deadline for bid submission is June 30, 2027.",
        "Deadline for tender submission is June 30, 2027.",
        "The bid shall remain valid until June 30, 2027.",
        "Liquidated damages for late completion shall be paid by June 30, 2027.",
        "The completion date is reviewed in the delivery report due June 30, 2027.",
        "The completion date is reviewed in the delivery report issued June 30, 2027, 30 days after notice.",
        "The warranty expires 30 days after taking over.",
        "Estimated completion of the works is June 30, 2027.",
        "La garantía deberá vencer el 30 de junio de 2027.",
        "Fecha de finalización de la garantía: 30/06/2027.",
        "9.2.1  Plazo de entrega de la oferta: 30 de junio de 2027.",
        "Plazo de entrega de la oferta: 30 de junio de 2027.",
        "La oferta tendrá validez hasta el 30 de junio de 2027.",
        "La penalización por retraso en la finalización de las obras se abonará el 30 de junio de 2027.",
        "La fecha de finalización se fija en un informe de entrega del 30 de junio de 2027.",
        "La garantía expira 30 días desde la recepción.",
        "La fecha de finalización: pendiente del hito previsto para el 30 de junio de 2027.",
    ],
)
def test_warranty_tender_penalty_and_report_dates_do_not_create_deadlines(clause):
    assert extract_deadline_candidates(clause) == ()


@pytest.mark.parametrize(
    ("contract", "expected_quote"),
    [
        (
            "Warranty expires by June 30, 2027. The Contractor shall achieve Completion by 31 July 2027.",
            "The Contractor shall achieve Completion by 31 July 2027.",
        ),
        (
            "La oferta vence el 30 de junio de 2027; Fecha de finalización: 31/07/2027.",
            "Fecha de finalización: 31/07/2027.",
        ),
    ],
)
def test_unrelated_date_does_not_mask_a_separate_completion_obligation(contract, expected_quote):
    (candidate,) = extract_deadline_candidates(contract)
    assert candidate.due == date(2027, 7, 31)
    assert contract[candidate.start : candidate.end] == expected_quote


@pytest.mark.parametrize(
    ("clause", "reason"),
    [
        ("Fecha de finalización: 31/06/2027.", "invalid_calendar_date"),
        ("Fecha de finalización: 30/06/2027 o 01/07/2027.", "ambiguous_multiple_dates"),
        ("Fecha de finalización: 30 días desde el acta.", "relative_to_event"),
    ],
)
def test_completion_date_does_not_guess(clause, reason):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due is None
    assert candidate.unresolved_reason == reason


@pytest.mark.parametrize(
    "clause",
    [
        "El plazo será de 30 días desde el acta.",
        "Delivery due 30 days after commencement.",
    ],
)
def test_relative_deadline_is_not_inferred(clause):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due is None
    assert candidate.unresolved_reason == "relative_to_event"


def test_override_gate(monkeypatch):
    from src.core.tasks.deadline_alerts import resolve_as_of

    monkeypatch.delenv("C2PRO_ALLOW_AS_OF_OVERRIDE", raising=False)
    with pytest.raises(ValueError, match="override disabled"):
        resolve_as_of("2027-01-01")
    monkeypatch.setenv("C2PRO_ALLOW_AS_OF_OVERRIDE", "1")
    assert resolve_as_of("2027-01-01") == date(2027, 1, 1)


def test_status_comments():
    from pydantic import ValidationError

    from src.alerts.adapters.http.deadline_router import DeadlineStatusPatch

    for status in ("at_risk", "completed"):
        with pytest.raises(ValidationError):
            DeadlineStatusPatch(status=status, comment=" ")
        assert DeadlineStatusPatch(status=status, comment=" Acta ").comment == "Acta"
    assert DeadlineStatusPatch(status="on_track").comment is None


@pytest.mark.parametrize(
    ("completion", "expected"),
    [
        ("31/12/2025", date(2025, 12, 31)),
        ("30/04/2026", date(2026, 4, 30)),
        ("December 31, 2025", date(2025, 12, 31)),
        ("2026-04-30", date(2026, 4, 30)),
    ],
)
def test_practical_completion_binds_its_own_date_not_the_commencement(completion, expected):
    source = (
        "3.1 The Works shall commence on 01/06/2025 and shall achieve Practical Completion "
        f"no later than {completion}, in accordance with the approved programme."
    )
    (candidate,) = extract_deadline_candidates(source)
    assert candidate.due == expected
    assert source[candidate.start : candidate.end] == candidate.quote


@pytest.mark.parametrize("completion", ["06/07/2026", "date in the June 2026 report"])
def test_practical_completion_does_not_reuse_the_other_date(completion):
    source = (
        "3.1 The Works shall commence on 2025-06-01 and shall achieve Practical Completion "
        f"no later than {completion}."
    )
    assert extract_deadline_candidates(source) == ()


def test_practical_completion_with_two_alternatives_has_no_fixed_date():
    (candidate,) = extract_deadline_candidates(
        "The Contractor shall reach Practical Completion by 30/04/2026 or 01/05/2026."
    )
    assert candidate.due is None
    assert candidate.unresolved_reason == "ambiguous_multiple_dates"


@pytest.mark.parametrize(
    "clause",
    [
        "Delivery is not due by 30 June 2027.",
        "La entrega no deberá realizarse antes del 30 de junio de 2027.",
        "Delivery was completed by 30 June 2027.",
        "Delivery isn't due by 30 June 2027.",
        "The works must not be completed by 30 June 2027.",
        "The work shall be delivered no earlier than 30 June 2027.",
        "The contractor must not deliver the acceptance record within 30 days after notice.",
        "The delivery was made by 30 June 2027.",
        "Delivery has already been completed by 30 June 2027.",
        "The works may be completed by 30 June 2027.",
        "The works should be completed by 30 June 2027.",
        "The contractor shall issue an update about delivery by 30 June 2027.",
        "Deadline for delivery was recorded by 30 June 2027.",
        "The contractor noted delivery due by 30 June 2027.",
        "La entrega no se realizará antes del 30 de junio de 2027.",
        "La entrega deberá realizarse no antes del 30 de junio de 2027.",
        "La entrega fue completada antes del 30 de junio de 2027.",
        "La entrega se completó antes del 30 de junio de 2027.",
        "El hito se completó antes del 30 de junio de 2027.",
        "La entrega fue realizada 30 días después del aviso.",
        "La entrega queda sin obligación de completarse antes del 30 de junio de 2027.",
        "La entrega podrá realizarse antes del 30 de junio de 2027.",
        "La fecha de finalización es no antes del 30 de junio de 2027.",
        "4.2 No se deberá entregar el acta antes del 30 de junio de 2027.",
    ],
)
def test_no_deadline_for_negated_historical_minimum_or_nonbinding_text(clause):
    assert extract_deadline_candidates(clause) == ()


@pytest.mark.parametrize(
    "clause",
    [
        "Delivery is due by 30 June 2027.",
        "Delivery must be completed by 30 June 2027.",
        "Delivery will be completed by 30 June 2027.",
        "The works shall be finished no later than 30 June 2027.",
        "The contractor shall deliver the acceptance record on or before 30 June 2027.",
        "La entrega deberá completarse antes del 30 de junio de 2027.",
        "Las obras deberán finalizar antes del 30 de junio de 2027.",
        "La entrega deberá realizarse a más tardar el 30 de junio de 2027.",
        "La obra deberá finalizar el 30/06/2027.",
    ],
)
def test_affirmative_binding_delivery_and_completion_still_create_deadlines(clause):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due == date(2027, 6, 30)
    assert candidate.unresolved_reason is None
    assert clause[candidate.start : candidate.end] == candidate.quote
