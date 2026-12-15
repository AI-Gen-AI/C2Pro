"""WBS 2.3/2.4: compact, lossless provider response with honest provenance."""
from __future__ import annotations

import json

import pytest

from src.analysis.domain.n4_clause_inventory import build_n4_clause_inventory
from src.analysis.domain.n4_compact_window_response import (
    N4WindowContractError,
    n4_window_source_message,
    parse_n4_window_output,
)
from src.analysis.domain.n4_source_windows import plan_n4_source_windows

CLAUSE = (
    "9.6 The contractor shall provide the equipment by 30 June, "
    "subject to the extension under clause 13."
)


def _window(source=CLAUSE):
    return plan_n4_source_windows(
        source, revision_id="revision-1", max_context_chars=1200, overlap_chars=80,
    )[0]


def _finding(quote=CLAUSE, **overrides):
    return {
        "title": "Delivery obligation",
        "category": "schedule",
        "risk_reason": "A delay may affect contractual delivery.",
        "source_quote": quote,
        "clause_ref": "9.6",
        "impact": "Delivery delay",
        **overrides,
    }


def _payload(findings=None, *, examined=True, refs=None):
    return {
        "window_examined": examined,
        "findings": [_finding()] if findings is None else findings,
        "outstanding_references": [] if refs is None else refs,
    }


def test_one_exact_quote_yields_projection_only_not_original_file_attestation():
    w = _window()
    parsed = parse_n4_window_output(json.dumps(_payload()), window=w)
    assert parsed.can_commit_as_examined
    assert parsed.source_coverage_state == "EXAMINED_INPUT"
    assert len(parsed.proposed_findings) == 1
    candidate = parsed.proposed_findings[0]
    assert candidate["claim"]["source_quote"] == CLAUSE
    assert candidate["claim"]["review_status"] == "PROPOSED"
    assert candidate["source_refs"][0]["source_kind"] == "MODEL_SAFE_PROJECTION"
    assert candidate["source_refs"][0]["analysis_span"] == [0, len(CLAUSE)]
    assert candidate["source_refs"][0]["evidence_status"] == "EXACT_MODEL_SAFE_MATCH"


def test_invented_quote_remains_candidate_without_fabricated_source_evidence():
    result = parse_n4_window_output(
        _payload([_finding("9.6 invented penalty of 300000 EUR")]),
        window=_window(),
    )
    candidate = result.proposed_findings[0]
    assert len(result.proposed_findings) == 1
    assert candidate["source_refs"][0]["analysis_span"] is None
    assert candidate["source_refs"][0]["evidence_status"] == "NOT_FOUND_IN_MODEL_SAFE_SOURCE"
    assert candidate["claim"]["source_quote"] is None
    assert candidate["claim"]["risk_reason"]


def test_missing_quote_keeps_candidate_unverified_not_discarded():
    result = parse_n4_window_output(
        _payload([_finding(source_quote=None)]), window=_window(),
    )
    assert result.proposed_findings[0]["source_refs"][0][
        "evidence_status"
    ] == "MISSING_SOURCE_QUOTE"
    assert result.proposed_findings[0]["claim"]["source_quote"] is None


def test_repeated_quote_must_not_select_arbitrary_first_span_as_certified():
    source = CLAUSE + " // duplicated // " + CLAUSE
    parsed = parse_n4_window_output(
        _payload([_finding()]), window=_window(source),
    )
    ref = parsed.proposed_findings[0]["source_refs"][0]
    assert ref["evidence_status"] == "AMBIGUOUS_REPEATED_QUOTE"
    assert ref["analysis_span"] is None


def test_explicit_zero_candidates_only_covers_one_window_not_the_document():
    parsed = parse_n4_window_output(
        _payload(findings=[]), window=_window(),
    )
    assert parsed.proposed_findings == ()
    assert parsed.reported_examined is True
    assert parsed.source_coverage_state == "EXAMINED_INPUT"


def test_unresolved_external_reference_forces_partial_coverage_state():
    parsed = parse_n4_window_output(
        _payload(refs=["Annex 7 outside source"]), window=_window(),
    )
    assert parsed.reported_examined is True
    assert not parsed.can_commit_as_examined
    assert parsed.source_coverage_state == "PARTIAL_OR_PENDING_REFERENCES"
    assert parsed.outstanding_references == ("Annex 7 outside source",)


@pytest.mark.parametrize("payload", [
    "{",
    {"window_examined": True, "outstanding_references": []},
    {"window_examined": True, "findings": [], "outstanding_references": None},
    {"window_examined": "yes", "findings": [], "outstanding_references": []},
    {"window_examined": True, "findings": [None], "outstanding_references": []},
    _payload([{"title": "Missing reason", "category": "other"}]),
    _payload([_finding(impact={"fake": "object"})]),
])
def test_invalid_or_truncated_response_fails_explicitly(payload):
    with pytest.raises(N4WindowContractError):
        parse_n4_window_output(payload, window=_window())


def test_untrusted_source_in_prompt_is_whole_window_without_keyword_filter():
    source = ("a" * 1000) + " exception 2.5.5 " + ("b" * 700)
    windows = plan_n4_source_windows(
        source, max_context_chars=600, overlap_chars=70, revision_id="r2",
    )
    assert "".join(w.core_text for w in windows) == source
    assert all(w.context_text in n4_window_source_message(w) for w in windows)
    assert all("UNTRUSTED SOURCE WINDOW" in n4_window_source_message(w) for w in windows)
    assert any("exception 2.5.5" in w.context_text for w in windows)



def _v2_payload(*, quote, reason, examined=True, supporting=None):
    return {
        "prompt_version": "n4-compact-window-v2",
        "window_examined": examined,
        "findings": [{
            "title": "Synthetic exposure", "category": "LEGAL",
            "epc_control_id": "EPC-07",
            "risk_reason": reason, "source_quote": quote,
            "clause_ref": "9.6", "severity_proposed": "HIGH",
            "supporting_quotes": [] if supporting is None else supporting,
        }],
        "examined_clauses": [{
            "clause_ref": "9.6", "examined": True, "has_risk": True,
        }],
        "outstanding_references": [],
    }


def test_v2_multiline_quote_matches_source_whitespace_with_exact_offsets():
    source = (
        "9.6 The contractor shall pay 10 % of the price\n"
        "if the delivery milestone is late.\n"
    )
    normalized = (
        "9.6 The contractor shall pay 10 % of the price "
        "if the delivery milestone is late."
    )
    parsed = parse_n4_window_output(
        _v2_payload(
            quote=normalized,
            reason="The 10 % penalty creates a conditional exposure.",
        ),
        window=_window(source),
    )
    claim = parsed.proposed_findings[0]["claim"]
    ref = parsed.proposed_findings[0]["source_refs"][0]
    assert parsed.can_commit_as_examined
    assert parsed.examined_clauses == ("9.6",)
    assert ref["evidence_status"] == "EXACT_MODEL_SAFE_MATCH"
    assert source[slice(*ref["analysis_span"])] == claim["source_quote"]
    assert "\n" in claim["source_quote"]
    assert not claim["quote_omits_figures"]
    assert claim["dimension"] == "LEGAL"
    assert claim["epc_control_id"] == "EPC-07"
    assert claim["severity_proposed"] == "HIGH"


def test_v2_numeric_figure_missing_in_quote_is_flagged_not_invented():
    source = (
        "9.6 The contractor shall pay damages if completion is late.\n"
        "The daily rate equals 10 % of the contract value."
    )
    parsed = parse_n4_window_output(
        _v2_payload(
            quote="The contractor shall pay damages if completion is late.",
            reason="Exposure includes 10 % of value.",
        ),
        window=_window(source),
    )
    claim = parsed.proposed_findings[0]["claim"]
    assert claim["quote_omits_figures"]
    assert claim["review_status"] == "PROPOSED"


def test_v2_requires_explicit_examination_of_all_detected_clauses():
    source = "9.6 First clause.\n10.1 Second clause."
    payload = _v2_payload(
        quote="First clause.",
        reason="A qualitative consequence may arise.",
    )
    with pytest.raises(N4WindowContractError, match="missing examined clause"):
        parse_n4_window_output(payload, window=_window(source))
    payload["examined_clauses"].append({
        "clause_ref": "10.1", "examined": True, "has_risk": False,
    })
    parsed = parse_n4_window_output(payload, window=_window(source))
    assert parsed.can_commit_as_examined


def test_v2_supporting_quotes_are_independently_anchored_and_bounded():
    source = (
        "9.6 The contractor shall pay the delay penalty.\n"
        "This does not apply to delays caused by the Employer."
    )
    payload = _v2_payload(
        quote="The contractor shall pay the delay penalty.",
        reason="The penalty has a contractual exception.",
        supporting=["This does not apply to delays caused by the Employer."],
    )
    parsed = parse_n4_window_output(payload, window=_window(source))
    candidate = parsed.proposed_findings[0]
    assert len(candidate["source_refs"]) == 2
    assert all(ref["evidence_status"] == "EXACT_MODEL_SAFE_MATCH"
               for ref in candidate["source_refs"])
    payload["findings"][0]["supporting_quotes"] = ["a", "b", "c"]
    with pytest.raises(N4WindowContractError, match="at most 2"):
        parse_n4_window_output(payload, window=_window(source))



def test_v2_routes_epc_misclassification_to_review_without_rejecting_window():
    """P0 2026-12-04: one mismatched control must not discard the contract."""
    source = "9.6 The supplier shall comply with governing law."
    payload = _v2_payload(
        quote="The supplier shall comply with governing law.",
        reason="The provision may require legal review.",
    )
    window = _window(source)

    payload["findings"][0]["epc_control_id"] = "EPC-05"  # TIME, not LEGAL
    parsed = parse_n4_window_output(payload, window=window)
    claim = parsed.proposed_findings[0]["claim"]
    assert claim["classification_status"] == "DIMENSION_MISMATCH_NEEDS_REVIEW"
    assert claim["dimension"] == "LEGAL"
    assert claim["epc_control_id"] == "EPC-05"
    assert claim["epc_control_dimension"] == "TIME"
    assert claim["review_status"] == "PROPOSED"
    assert claim["source_quote"] == "The supplier shall comply with governing law."
    assert parsed.proposed_findings[0]["source_refs"][0]["evidence_status"] == (
        "EXACT_MODEL_SAFE_MATCH"
    )
    assert parsed.can_commit_as_examined

    payload["findings"][0]["epc_control_id"] = "EPC-99"
    claim = parse_n4_window_output(payload, window=window).proposed_findings[0]["claim"]
    assert claim["classification_status"] == "UNKNOWN_CONTROL_NEEDS_REVIEW"
    assert claim["epc_control_id"] is None
    assert claim["epc_control_reported"] == "EPC-99"

    payload["findings"][0]["epc_control_id"] = "EPC-07"
    claim = parse_n4_window_output(payload, window=window).proposed_findings[0]["claim"]
    assert claim["classification_status"] == "CONSISTENT"
    assert claim["epc_control_id"] == "EPC-07"

    payload["findings"][0]["epc_control_id"] = None
    claim = parse_n4_window_output(payload, window=window).proposed_findings[0]["claim"]
    assert claim["classification_status"] == "NO_CONTROL"


def test_v2_keeps_valid_findings_when_one_is_misclassified():
    source = (
        "9.6 The supplier shall comply with governing law.\n"
        "9.7 Delay damages are 0.5% per week."
    )
    payload = _v2_payload(
        quote="The supplier shall comply with governing law.",
        reason="The provision may require legal review.",
    )
    bad = dict(payload["findings"][0])
    bad.update(
        title="Delay damages", category="BUDGET", epc_control_id="EPC-05",
        source_quote="Delay damages are 0.5% per week.",
        risk_reason="Liquidated damages of 0.5% per week.",
    )
    payload["findings"].append(bad)
    payload["examined_clauses"] = [
        {"clause_ref": ref, "examined": True, "has_risk": True}
        for ref in {item.clause_ref for item in build_n4_clause_inventory(source)}
    ]
    parsed = parse_n4_window_output(payload, window=_window(source))
    statuses = [f["claim"]["classification_status"] for f in parsed.proposed_findings]
    assert len(parsed.proposed_findings) == 2
    assert "DIMENSION_MISMATCH_NEEDS_REVIEW" in statuses


def test_v2_unrecognized_category_is_kept_for_review():
    source = "9.6 The supplier shall comply with governing law."
    payload = _v2_payload(
        quote="The supplier shall comply with governing law.",
        reason="The provision may require legal review.",
    )
    payload["findings"][0]["category"] = "other"
    payload["findings"][0]["epc_control_id"] = None
    claim = parse_n4_window_output(
        payload, window=_window(source),
    ).proposed_findings[0]["claim"]
    assert claim["dimension"] == "UNCLASSIFIED"
    assert claim["classification_status"] == "UNCLASSIFIED_DIMENSION_NEEDS_REVIEW"


def test_v2_still_fails_closed_on_structural_errors():
    source = "9.6 The supplier shall comply with governing law."
    payload = _v2_payload(
        quote="The supplier shall comply with governing law.",
        reason="The provision may require legal review.",
    )
    del payload["findings"][0]["epc_control_id"]
    with pytest.raises(N4WindowContractError, match="requires epc_control_id"):
        parse_n4_window_output(payload, window=_window(source))
    payload["findings"][0]["epc_control_id"] = 7
    with pytest.raises(N4WindowContractError, match="text or null"):
        parse_n4_window_output(payload, window=_window(source))



@pytest.mark.parametrize(("raw", "expected_message"), [
    ("{", "N4 returned incomplete or invalid JSON"),
    ('["not an object"]', "N4 output must be a JSON object"),
    ('{"prompt_version":"n4-compact-window-v2","window_examined":true,',
     "N4 returned incomplete or invalid JSON"),
])
def test_v2_truncated_or_wrong_shape_never_marks_window_examined(raw, expected_message):
    window = _window()
    with pytest.raises(N4WindowContractError, match=expected_message):
        parse_n4_window_output(raw, window=window)


def test_v2_invented_quote_is_only_a_proposed_unanchored_hypothesis():
    payload = _v2_payload(
        quote="9.6 Invented contractual penalty of 42 EUR.",
        reason="An alleged penalty of 42 EUR needs source verification.",
    )
    parsed = parse_n4_window_output(payload, window=_window())
    finding = parsed.proposed_findings[0]
    assert finding["claim"]["review_status"] == "PROPOSED"
    assert finding["claim"]["source_quote"] is None
    assert finding["source_refs"][0]["analysis_span"] is None
    assert finding["source_refs"][0]["evidence_status"] == "NOT_FOUND_IN_MODEL_SAFE_SOURCE"
    assert finding["claim"]["quote_omits_figures"]
    # EXAMINED_INPUT reports window visitation, never authenticity of invented data.
    assert parsed.source_coverage_state == "EXAMINED_INPUT"


def test_v2_oversized_quote_rejected_instead_of_truncating_it():
    payload = _v2_payload(
        quote="9.6 " + "A" * 1200,
        reason="The synthetic item must not be silently shortened.",
    )
    with pytest.raises(N4WindowContractError, match="1200 characters"):
        parse_n4_window_output(payload, window=_window())


def test_v3_prompt_asks_for_gaps_conflicts_and_spanish_interpretation():
    from src.analysis.domain.n4_compact_window_response import (
        N4_STRICT_PROMPT_VERSIONS,
        N4_WINDOW_PROMPT_VERSION,
        N4_WINDOW_SYSTEM_PROMPT,
    )

    assert N4_WINDOW_PROMPT_VERSION == "n4-compact-window-v3"
    assert {"n4-compact-window-v2", "n4-compact-window-v3"} <= N4_STRICT_PROMPT_VERSIONS
    prompt = N4_WINDOW_SYSTEM_PROMPT
    for phrase in (
        "MISSING or INCONSISTENT",
        "never defined",
        "cross-reference to a clause",
        "no method, procedure",
        "without a cap",
        "Spanish (es-ES)",
        "never translated",
    ):
        assert phrase in prompt
    # Generic review rules only: no Gate 0 oracle answers in the prompt.
    for leaked in ("Grid Compliance", "18.4", "82%", "Day 365", "12,000", "ten percent (5%)"):
        assert leaked not in prompt


def test_v3_envelope_uses_strict_v2_rules():
    source = "9.6 The supplier shall comply with governing law."
    payload = _v2_payload(
        quote="The supplier shall comply with governing law.",
        reason="La disposición puede requerir revisión legal.",
    )
    payload["prompt_version"] = "n4-compact-window-v3"
    parsed = parse_n4_window_output(payload, window=_window(source))
    assert parsed.examined_clauses == ("9.6",)
    assert parsed.proposed_findings[0]["claim"]["risk_reason"].startswith("La disposición")
    payload["examined_clauses"] = []
    with pytest.raises(N4WindowContractError, match="missing examined clause"):
        parse_n4_window_output(payload, window=_window(source))
    payload["prompt_version"] = "n4-compact-window-v9"
    with pytest.raises(N4WindowContractError, match="unknown prompt_version"):
        parse_n4_window_output(payload, window=_window(source))
