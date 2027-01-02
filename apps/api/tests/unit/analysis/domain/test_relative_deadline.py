"""Las dos premisas literales del plazo relativo, y todo lo que se abstiene.

El plazo relativo solo se compara con el Taking-Over cuando las dos premisas
(comienzo y duración) son literales, del mismo documento y revisión, y la
aritmética publicada coincide. Cualquier otra formulación se rechaza aquí, antes
de persistir o mostrar una observación.
"""
from __future__ import annotations

import hashlib
from datetime import date
from uuid import uuid4

import pytest

from src.analysis.domain import relative_deadline as domain

START = (
    '"Commencement Date" means the date on which the Employer issues written notice to '
    "the Contractor to commence the Works, which the Parties have agreed shall be 1 March 2027."
)
DURATION = (
    "The Contractor shall complete the whole of the Works, including the passing of all "
    "tests, so as to be entitled to the Taking-Over Certificate within three hundred "
    "(300) days from the Commencement Date."
)
GLOBAL_SCOPE = (
    "the whole of the Works, including the passing of all tests, so as to be entitled to "
    "the Taking-Over Certificate"
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _quote(document_id: str, revision_id: str, locator: str, text: str) -> dict[str, object]:
    return {
        "role": "verified_document_quote",
        "document_id": document_id,
        "revision_id": revision_id,
        "source_locator": locator,
        "source_quote": text,
        "source_quote_sha256": _sha(text),
    }


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "role": "original_source_row",
        "document_id": str(uuid4()),
        "revision_id": str(uuid4()),
        "source_locator": "Schedule!18",
        "blob_sha256": "b" * 64,
        "unit_sha256": "u" * 64,
        "family": "schedule",
        "payload": {"kind": "activity", "task": "Taking-Over", "end_date": "2028-02-04"},
    }
    row.update(overrides)
    return row


def _relative_item(**overrides: object) -> dict[str, object]:
    document_id, revision_id = str(uuid4()), str(uuid4())
    item: dict[str, object] = {
        "rule_id": "DET-CRS-SCHDEAD",
        "summary": "El hito previsto supera el plazo contractual",
        "state": "PROVISIONAL",
        "scored": False,
        "requires_human_review": True,
        "compared_values": {
            "deadline_basis": "RELATIVE_TO_COMMENCEMENT",
            "commencement_date": "2027-03-01",
            "duration_days": 300,
            "contract_deadline": "2027-12-26",
            "planned_finish": "2028-02-04",
            "overrun_days": 40,
        },
        "sources": [
            _quote(document_id, revision_id, "chunk:0", START),
            _quote(document_id, revision_id, "chunk:1", DURATION),
            _row(),
        ],
    }
    item.update(overrides)
    return item


def test_commencement_reads_the_literal_date_in_words_and_iso() -> None:
    assert domain.commencement(START) == date(2027, 3, 1)
    assert domain.commencement(START.replace("1 March 2027", "2027-03-01")) == date(2027, 3, 1)


@pytest.mark.parametrize(
    "quote",
    [
        START.replace("1 March 2027", "31 February 2027"),
        # Cualquier condición sobre la fecha la deja de ser literal.
        START.replace("issues written notice", "issues, unless the Engineer directs otherwise, written notice"),
        "The Commencement Date is 1 March 2027.",
    ],
)
def test_commencement_abstains_without_a_literal_unqualified_date(quote: str) -> None:
    assert domain.commencement(quote) is None


@pytest.mark.parametrize(
    "duration,expected",
    [
        (DURATION, 300),
        (DURATION.replace("three hundred (300)", "twenty five (25)"), 25),
        (DURATION.replace("three hundred (300)", "one hundred (100)"), 100),
        (DURATION.replace("three hundred (300)", "one thousand (1000)"), 1000),
        (DURATION.replace("three hundred (300) days", "30 days"), 30),
    ],
)
def test_completion_days_reads_the_literal_duration(duration: str, expected: int) -> None:
    assert domain.completion_days(duration) == expected


@pytest.mark.parametrize(
    "duration",
    [
        DURATION.replace("(300)", "(301)"),  # palabras y cifra no coinciden
        DURATION.replace("(300)", "(0)"),  # fuera del rango admitido
        DURATION.replace(GLOBAL_SCOPE, "the Works for Lot A"),  # plazo de una parte
        DURATION.replace("the Works, including", "the Works unless varied, including"),
        DURATION.replace("days from the Commencement Date", "working days from the Commencement Date"),
    ],
)
def test_completion_days_abstains_without_a_literal_global_duration(duration: str) -> None:
    assert domain.completion_days(duration) is None


def test_relative_parts_returns_the_two_quotes_and_the_row() -> None:
    item = _relative_item()
    parts = domain.relative_parts(item)
    assert parts is not None
    quotes, row = parts
    assert [q["source_quote"] for q in quotes] == [START, DURATION]
    assert row["source_locator"] == "Schedule!18"


def test_relative_parts_accepts_a_single_quote_when_the_basis_is_absolute() -> None:
    item = _relative_item(compared_values={}, sources=[_quote(str(uuid4()), str(uuid4()), "chunk:0", START), _row()])
    assert domain.relative_parts(item) is not None


@pytest.mark.parametrize(
    "mutate",
    [
        # Forma del contenedor.
        lambda item: item.update(sources=None),
        lambda item: item.update(sources=[_quote(str(uuid4()), str(uuid4()), "chunk:0", START), "no-es-dict"]),
        lambda item: item.update(sources=item["sources"][:2]),  # sin fila original
        # Base declarada como relativa pero sin las dos premisas.
        lambda item: item.update(sources=[item["sources"][0], item["sources"][2]]),
        lambda item: item.update(sources=[*item["sources"][:2], item["sources"][0], item["sources"][2]]),
        # Regla y familia.
        lambda item: item.update(rule_id="DET-CRS-OTRA"),
        lambda item: item.update(sources=[*item["sources"][:2], _row(family="budget")]),
        # Las dos premisas tienen que venir del mismo documento y revisión.
        lambda item: item.update(
            sources=[
                item["sources"][0],
                _quote(str(uuid4()), str(uuid4()), "chunk:1", DURATION),
                item["sources"][2],
            ]
        ),
        # Sin localizador no hay cita verificable.
        lambda item: item.update(
            sources=[{**item["sources"][0], "source_locator": ""}, item["sources"][1], item["sources"][2]]
        ),
        # La fila original no puede ser el mismo documento que las citas.
        lambda item: item.update(
            sources=[*item["sources"][:2], _row(document_id=item["sources"][0]["document_id"])]
        ),
        # Las dos premisas no pueden salir del mismo fragmento.
        lambda item: item.update(
            sources=[
                item["sources"][0],
                {**item["sources"][1], "source_locator": item["sources"][0]["source_locator"]},
                item["sources"][2],
            ]
        ),
        # Fuera de un fragmento indexado no hay autoridad literal.
        lambda item: item.update(
            sources=[{**item["sources"][0], "source_locator": "page:1"}, item["sources"][1], item["sources"][2]]
        ),
        # Huella que no corresponde al texto.
        lambda item: item.update(
            sources=[{**item["sources"][0], "source_quote_sha256": "0" * 64}, item["sources"][1], item["sources"][2]]
        ),
        # Dos comienzos y ninguna duración.
        lambda item: item.update(
            sources=[item["sources"][0], _quote(item["sources"][0]["document_id"], item["sources"][0]["revision_id"], "chunk:2", START), item["sources"][2]]
        ),
        # Aritmética publicada que no cuadra con las premisas.
        lambda item: item.update(
            compared_values={**item["compared_values"], "overrun_days": 41}
        ),
        # El hito previsto no supera el plazo: no hay discrepancia que mostrar.
        lambda item: item.update(
            compared_values={**item["compared_values"], "planned_finish": "2027-12-01"}
        ),
        # Fecha prevista ilegible.
        lambda item: item.update(
            compared_values={**item["compared_values"], "planned_finish": "04/02/2028"}
        ),
    ],
)
def test_relative_parts_rejects_incomplete_or_inconsistent_observations(mutate) -> None:
    item = _relative_item()
    mutate(item)
    assert domain.relative_parts(item) is None


def test_relative_parts_rejects_a_non_relative_basis_carrying_deadline_keys() -> None:
    item = _relative_item(
        compared_values={"deadline_basis": "ABSOLUTE", "commencement_date": "2027-03-01"},
        sources=[_quote(str(uuid4()), str(uuid4()), "chunk:0", START), _row()],
    )
    assert domain.relative_parts(item) is None


@pytest.mark.parametrize(
    "task,expected",
    [
        ("Taking-Over", True),
        ("taking over certificate", True),
        ("Final handover", True),
        ("O&M year 1", False),
        ("", False),
        ("Taking-Over and defects", False),
    ],
)
def test_taking_over_milestone_only_accepts_the_handover(task: str, expected: bool) -> None:
    assert domain.taking_over_milestone(task) is expected


def test_relative_row_matches_accepts_a_non_relative_finding() -> None:
    assert domain.relative_row_matches({"compared_values": {}}, {"family": "budget"}) is True


def test_relative_row_matches_accepts_the_current_taking_over_row() -> None:
    assert domain.relative_row_matches(_relative_item(), _row()) is True


@pytest.mark.parametrize(
    "row",
    [
        _row(family="budget"),
        _row(payload=None),
        _row(payload={"kind": "milestone", "task": "Taking-Over", "end_date": "2028-02-04"}),
        _row(payload={"kind": "activity", "task": "Taking-Over", "end_date": "04/02/2028"}),
        _row(payload={"kind": "activity", "task": "Taking-Over", "end_date": "2028-02-05"}),
        _row(payload={"kind": "activity", "task": "O&M year 1", "end_date": "2028-02-04"}),
    ],
)
def test_relative_row_matches_rejects_any_other_canonical_row(row: dict[str, object]) -> None:
    assert domain.relative_row_matches(_relative_item(), row) is False
