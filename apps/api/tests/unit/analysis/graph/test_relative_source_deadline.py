"""A derived contractual date needs both literal premises and the planned milestone."""
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.analysis.adapters.graph.source_clause_evidence import extract_literal_source_quotes
from src.analysis.adapters.graph.structured_source_comparison import compare_original_source_rows
from src.analysis.domain.contracts import DocumentArtifact
from src.reporting.domain.current_state_report import SourceDiscrepancyItem
from tests.unit.analysis.graph.test_structured_source_comparison import _unit

START = ('"Commencement Date" means the date on which the Employer issues written notice to '
         'the Contractor to commence the Works, which the Parties have agreed shall be 1 March 2027.')
DURATION = ('The Contractor shall complete the whole of the Works, including the passing of all '
            'tests, so as to be entitled to the Taking-Over Certificate within three hundred '
            '(300) days from the Commencement Date.')


def _case(start=START, duration=DURATION):
    contract = DocumentArtifact(document_id=str(uuid4()), document_revision_id=str(uuid4()),
                                doc_type="contract", extracted_risks=[])
    quotes = []
    for i, content in enumerate((start, duration)):
        quotes += extract_literal_source_quotes(document_id=contract.document_id,
            revision_id=contract.document_revision_id, chunk_id=str(i), doc_type="contract", content=content)
    row = _unit("schedule", {"task": "Taking-Over", "end_date": "2028-02-04"}, loc="Schedule!18")
    return contract, quotes, row


def test_relative_deadline_conserves_three_independent_evidence_objects():
    contract, quotes, row = _case()
    result = compare_original_source_rows([contract], [row], quotes)
    assert len(result["findings"]) == 1, result
    finding = result["findings"][0]
    assert finding["rule_id"] == "DET-CRS-SCHDEAD"
    assert finding["compared_values"] == {
        "deadline_basis": "RELATIVE_TO_COMMENCEMENT", "commencement_date": "2027-03-01",
        "duration_days": 300, "contract_deadline": "2027-12-26", "planned_finish": "2028-02-04",
        "overrun_days": 40,
    }
    assert finding["state"] == "PROVISIONAL" and not finding["scored"]
    assert finding["requires_human_review"] is True
    assert len(finding["sources"]) == 3
    assert {s["source_quote"] for s in finding["sources"][:2]} == {START, DURATION}
    assert all(s["revision_id"] == contract.document_revision_id for s in finding["sources"][:2])
    assert finding["sources"][2]["source_locator"] == "Schedule!18"
    payload = {k: v for k, v in finding.items() if k != "reason"}
    assert len(SourceDiscrepancyItem.model_validate(payload).sources) == 3
    for bad in (payload["sources"][:1] + payload["sources"][2:],
                [payload["sources"][0], payload["sources"][0], payload["sources"][2]],
                [payload["sources"][0], {**payload["sources"][1], "revision_id": str(uuid4())}, payload["sources"][2]]):
        with pytest.raises(ValidationError):
            SourceDiscrepancyItem.model_validate({**payload, "sources": bad})


@pytest.mark.parametrize("start,duration", [
    (START.replace("1 March 2027", "31 February 2027"), DURATION),
    (START, DURATION.replace("(300)", "(301)")),
    (START, DURATION.replace("days from", "working days from")),
    (START, DURATION.replace("Date.", "Date unless otherwise agreed.")),
    (START, DURATION.replace("shall complete", "shall not complete")),
    # Un plazo parcial o condicional no es el plazo del conjunto: no se compara con el Taking-Over.
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works for Lot A")),
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works of Phase 1")),
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works if the permit is granted")),
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works for Building A")),
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works relating to the access road")),
    (START, DURATION.replace(
        "the whole of the Works, including the passing of all tests, so as to be entitled to the "
        "Taking-Over Certificate", "the Works upon receipt of the required permit")),
])
def test_invalid_or_qualified_date_not_assessed(start, duration):
    contract, quotes, row = _case(start, duration)
    assert not compare_original_source_rows([contract], [row], quotes)["findings"]


def test_missing_or_conflicting_premises_and_ambiguous_milestones_not_assessed():
    contract, quotes, row = _case()
    assert not compare_original_source_rows([contract], [row], quotes[:1])["findings"]
    tampered = deepcopy(quotes)
    if len(tampered) > 1:
        tampered[1]["revision_id"] = str(uuid4())
    assert not compare_original_source_rows([contract], [row], tampered)["findings"]
    other = extract_literal_source_quotes(document_id=contract.document_id,
        revision_id=contract.document_revision_id, chunk_id="conflict", doc_type="contract",
        content=START.replace("1 March 2027", "2 March 2027"))
    assert not compare_original_source_rows([contract], [row], quotes + other)["findings"]
    other_row = _unit("schedule", {"task": "Taking-Over", "end_date": "2028-02-05"}, loc="Schedule!19")
    assert not compare_original_source_rows([contract], [row, other_row], quotes)["findings"]
    non_milestone = _unit("schedule", {"task": "O&M year 1", "end_date": "2029-01-01"}, loc="Schedule!20")
    assert not compare_original_source_rows([contract], [non_milestone], quotes)["findings"]
