from datetime import date
from uuid import uuid4

from src.alerts.adapters.persistence.contract_deadlines import _citation_pages, _clause_deadlines


def test_pages_require_full_literal_evidence_and_allow_whitespace_seams():
    text = "Due 2027-06-30"
    first = {"page": 2, "start_offset": 0, "end_offset": 3}
    last = {"page": 3, "start_offset": 4, "end_offset": len(text)}
    assert _citation_pages(text, 0, len(text), [first, last]) == (2, 3)
    assert _citation_pages(text, 0, len(text), [last]) is None
    assert _citation_pages(text, 0, len(text), [first]) is None
    assert _citation_pages(text, 0, len(text), [{**first, "end_offset": 2}, last]) is None


def test_clauses_need_valid_revision_offsets_and_page_evidence():
    text = "Completion date: 30 June 2027."
    spans = [{"page": 1, "start_offset": 0, "end_offset": len(text)}]
    clause = {
        "id": uuid4(),
        "title": None,
        "text_start_offset": 0,
        "text_end_offset": len(text),
        "full_text": text,
    }
    revision = uuid4()
    (result,) = tuple(_clause_deadlines(clause, text, spans, revision))
    assert result.title == "Plazo contractual"
    assert result.due == date(2027, 6, 30)
    assert not tuple(
        _clause_deadlines({**clause, "text_start_offset": None}, text, spans, revision)
    )
    assert not tuple(
        _clause_deadlines({**clause, "full_text": text.lower()}, text, spans, revision)
    )
    assert not tuple(_clause_deadlines(clause, text, [], revision))
