"""WP2: playbook, prompt rendering and output schema for the global review."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.core.ai.review.prompts.review_global_v1 import (
    PROMPT_VERSION,
    ReviewFinding,
    ReviewGlobalOutput,
    build_system_prompt,
    build_user_prompt,
    coverage_problem,
    finding_evidence_problem,
    load_playbook,
)

pytestmark = pytest.mark.unit


def _coverage() -> list[dict[str, object]]:
    return [
        {"epc_control_id": cid, "status": "CONFORME", "clause_refs": ["1"], "note": "ok"}
        for cid in sorted(EPC_CONTROL_DIMENSIONS)
    ]


def _quote(page: int = 1) -> dict[str, object]:
    return {"text": "texto literal", "page": page, "clause_ref": "5.1"}


def _finding(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "finding_type": "RIESGO",
        "title": "t",
        "analysis": "a",
        "quotes": [_quote()],
        "severity": "ALTA",
        "epc_control_id": "EPC-07",
        "negotiation_ask": "pedir tope",
        "sections_reviewed": [],
    }
    base.update(overrides)
    return base


def test_playbook_mirrors_the_20_epc_controls() -> None:
    playbook = load_playbook()
    controls = playbook["controls"]
    assert [c["id"] for c in controls] == sorted(EPC_CONTROL_DIMENSIONS)  # type: ignore[index]
    for c in controls:  # type: ignore[attr-defined]
        assert c["dimension"] == EPC_CONTROL_DIMENSIONS[c["id"]]
        assert c["name"] and c["check"] and c["red_flags"] and c["absence"] and c["typical_ask"]


def test_system_prompt_renders_every_control_and_is_stable() -> None:
    prompt = build_system_prompt()
    for cid in EPC_CONTROL_DIMENSIONS:
        assert cid in prompt
    assert "DATOS NO FIABLES" in prompt
    assert prompt == build_system_prompt()  # deterministic for prompt caching
    assert PROMPT_VERSION == "review-global-v1"


def test_user_prompt_marks_physical_pages_in_order() -> None:
    prompt = build_user_prompt(document_label="doc", pages=["uno", "dos"])
    assert prompt.index("<<<PAGINA 1>>>\nuno") < prompt.index("<<<PAGINA 2>>>\ndos")
    with pytest.raises(ValueError):
        build_user_prompt(document_label="doc", pages=[])


def test_valid_output_parses() -> None:
    out = ReviewGlobalOutput.model_validate(
        {
            "document_examined_completely": True,
            "findings": [
                _finding(),
                _finding(finding_type="INCOHERENCIA", quotes=[_quote(1), _quote(3)]),
                _finding(finding_type="AUSENCIA", quotes=[], sections_reviewed=["12", "Anexo B"]),
            ],
            "control_coverage": _coverage(),
            "outstanding_references": ["Anexo C"],
        }
    )
    assert len(out.findings) == 3
    assert coverage_problem(out) is None
    assert all(finding_evidence_problem(f) is None for f in out.findings)


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"quotes": []}, "RIESGO_WITHOUT_QUOTE"),
        ({"finding_type": "INCOHERENCIA"}, "INCOHERENCIA_WITHOUT_TWO_QUOTES"),
        (
            {"finding_type": "AUSENCIA", "quotes": [], "sections_reviewed": []},
            "AUSENCIA_WITHOUT_SECTIONS_REVIEWED",
        ),
        ({"quotes": [_quote(), _quote(), _quote(), _quote()]}, "TOO_MANY_QUOTES"),
        ({"quotes": [_quote(page=0)]}, "INVALID_QUOTE"),
    ],
)
def test_inadmissible_findings_are_flagged_individually(
    overrides: dict[str, object], problem: str
) -> None:
    finding = ReviewFinding.model_validate(_finding(**overrides))
    assert finding_evidence_problem(finding) == problem


def test_admissible_finding_has_no_problem() -> None:
    assert finding_evidence_problem(ReviewFinding.model_validate(_finding())) is None


@pytest.mark.parametrize(
    "overrides",
    [{"epc_control_id": "EPC-21"}, {"severity": "CRITICAL"}, {"unexpected": "field"}],
)
def test_schema_rejects_values_outside_the_contract(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ReviewFinding.model_validate(_finding(**overrides))


def test_coverage_must_list_each_control_exactly_once() -> None:
    coverage = _coverage()
    coverage[-1] = dict(coverage[0])
    out = ReviewGlobalOutput.model_validate(
        {
            "document_examined_completely": True,
            "findings": [],
            "control_coverage": coverage,
            "outstanding_references": [],
        }
    )
    assert coverage_problem(out) == "CONTROL_COVERAGE_INCOMPLETE_OR_DUPLICATED"
