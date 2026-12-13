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
    cap_absence_severity,
    coverage_problem,
    finding_evidence_problem,
    load_playbook,
    prompt_version,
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


def test_core_playbook_mirrors_the_20_epc_controls() -> None:
    playbook = load_playbook()
    assert [c["id"] for c in playbook.controls] == sorted(EPC_CONTROL_DIMENSIONS)
    for c in playbook.controls:
        assert c["dimension"] == EPC_CONTROL_DIMENSIONS[str(c["id"])]
        assert c["absence_severity_cap"] in {"CRITICA", "ALTA", "MEDIA", "BAJA", "NINGUNA"}
        for field in ("primary_scope", "check", "critical_triggers", "red_flags"):
            assert c[field], (c["id"], field)
    assert playbook.packs == ()
    assert playbook.jurisdiction is None


def test_absence_caps_protect_controls_whose_absence_favours_the_contractor() -> None:
    playbook = load_playbook()
    assert playbook.absence_cap("EPC-03") == "NINGUNA"
    for cid in ("EPC-05", "EPC-06", "EPC-15"):
        assert playbook.absence_cap(cid) == "BAJA"


def test_packs_and_jurisdiction_are_opt_in_and_tagged() -> None:
    core = build_system_prompt(load_playbook())
    full_pb = load_playbook(("energia_planta",), "es")
    full = build_system_prompt(full_pb)
    for tag in ("[pack energia_planta]", "[ley es]"):
        assert tag not in core
        assert tag in full
    assert "REGLAS DE LEY [ley es]" in full
    assert "ley aplicable" in full
    assert full_pb.fingerprint != load_playbook().fingerprint
    assert prompt_version(full_pb).startswith("review-global-v1-directed-coverage-v3+pb.")


def test_unknown_pack_or_jurisdiction_fails_closed() -> None:
    with pytest.raises(ValueError):
        load_playbook(("no_existe",))
    with pytest.raises(ValueError):
        load_playbook((), "zz")


def test_system_prompt_renders_every_control_and_is_stable() -> None:
    prompt = build_system_prompt()
    for cid in EPC_CONTROL_DIMENSIONS:
        assert cid in prompt
    assert "DATOS NO FIABLES" in prompt
    assert prompt == build_system_prompt()  # deterministic for prompt caching
    assert PROMPT_VERSION == "review-global-v1-directed-coverage-v3"


def test_prompt_pins_recall_and_control_state_wording() -> None:
    flat = " ".join(build_system_prompt().split())
    assert "entre 0 y 5" not in flat
    assert "¿recomendaría un director de compras con experiencia NO firmar" in flat
    assert "No rebajes una CRITICA real." in flat
    for sentence in (
        "La calibración de severidad nunca reduce el número de problemas que reportas.",
        "Reporta cada problema material como hallazgo propio, también los de severidad MEDIA y BAJA.",
        "No fusiones problemas que surgen de obligaciones o cláusulas distintas.",
        "Para cada uno de los 20 controles EPC, considera todas las cláusulas relevantes antes de "
        "concluir.",
        "CON_RIESGO si el control tiene al menos un hallazgo RIESGO o INCOHERENCIA de CUALQUIER "
        "severidad. CONFORME solo si el control se ha examinado y no tiene ningún hallazgo RIESGO "
        "ni INCOHERENCIA.",
    ):
        assert sentence in flat
    assert "solo si el control tiene al menos un hallazgo ALTA o CRITICA" not in flat
    assert "márcalo CONFORME y menciona esos hallazgos" not in flat


@pytest.mark.parametrize(
    ("control", "severity", "expected"),
    [
        ("EPC-03", "CRITICA", None),  # cap NINGUNA: coverage only
        ("EPC-05", "CRITICA", "BAJA"),  # downgraded
        ("EPC-07", "CRITICA", "CRITICA"),  # allowed
        ("EPC-16", "BAJA", "BAJA"),  # below cap untouched
    ],
)
def test_absence_severity_is_capped_by_code(
    control: str, severity: str, expected: str | None
) -> None:
    finding = ReviewFinding.model_validate(
        _finding(
            finding_type="AUSENCIA",
            quotes=[],
            sections_reviewed=["1"],
            epc_control_id=control,
            severity=severity,
        )
    )
    capped = cap_absence_severity(finding, load_playbook())
    assert (capped.severity if capped else None) == expected


def test_absence_without_control_is_dropped_by_the_cap() -> None:
    finding = ReviewFinding.model_validate(
        _finding(
            finding_type="AUSENCIA",
            quotes=[],
            sections_reviewed=["1"],
            epc_control_id=None,
            severity="CRITICA",
        )
    )
    assert cap_absence_severity(finding, load_playbook()) is None


def test_cap_never_touches_non_absence_findings() -> None:
    finding = ReviewFinding.model_validate(_finding(epc_control_id="EPC-03", severity="CRITICA"))
    assert cap_absence_severity(finding, load_playbook()) is finding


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
        (
            {"finding_type": "AUSENCIA", "quotes": [], "sections_reviewed": ["  ", ""]},
            "AUSENCIA_WITHOUT_SECTIONS_REVIEWED",
        ),
        (
            {
                "finding_type": "AUSENCIA",
                "quotes": [],
                "sections_reviewed": ["1"],
                "epc_control_id": None,
            },
            "AUSENCIA_WITHOUT_CONTROL",
        ),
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
    payload = _finding(**overrides)
    with pytest.raises(ValidationError):
        ReviewFinding.model_validate(payload)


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
