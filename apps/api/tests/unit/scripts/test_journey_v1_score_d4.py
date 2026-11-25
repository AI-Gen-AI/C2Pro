"""B4 synthetic-only contract tests. No service, corpus, or provider."""
from dataclasses import replace
from hashlib import sha256

import pytest

from scripts.journey_v1_score_d4 import (
    CRITICAL_IDS,
    Citation,
    Control,
    Fact,
    Finding,
    Oracle,
    Page,
    ProjectionSpan,
    QuotePart,
    Run,
    SourceBundle,
    SourceDocument,
    WindowCoverage,
    evaluate_case,
    oracle_digest,
    source_digest,
)


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def case():
    ids = sorted(CRITICAL_IDS)
    clauses = {i: f"Synthetic clause {i}: cap 10%." for i in ids}
    first = "\n".join(clauses[i] for i in ids[:8])
    third = "\n".join(clauses[i] for i in ids[8:])
    doc = SourceDocument(
        "SYN-DOC", "SYN-REV-1", digest("blob"), digest(first + third),
        digest(first + third), 3,
        (Page(1, first, True), Page(2, "", True), Page(3, third, True)),
        "SYN-source-proof", first + third,
        (ProjectionSpan(1, 0, len(first)), ProjectionSpan(3, len(first), len(first + third))),
        "SYN-N2-proof",
    )
    source = SourceBundle("SYN-CASE", (doc,))
    controls = tuple(
        Control(i, i in CRITICAL_IDS, "PRESENT" if i in CRITICAL_IDS else "ABSENT",
                (Fact(f"F{i}", ("SYN-DOC",), ("10%",)),) if i in CRITICAL_IDS else ())
        for i in range(1, 21)
    )
    oracle = Oracle(source.case_id, source_digest(source), "SYN-human-approval", 1, controls)
    findings = []
    for i in ids:
        number, page = (1, first) if i in ids[:8] else (3, third)
        quote = clauses[i]
        start = page.index(quote)
        cite = Citation("PRIMARY", quote, (
            QuotePart("SYN-DOC", "SYN-REV-1", number, start, start + len(quote)),
        ))
        findings.append(Finding(f"R{i}", f"EPC-{i:02}", "MATCH", "SYN-adjudication",
                                f"F{i}", (cite,), "CONFIRMED"))
    coverage = WindowCoverage("SYN-ledger", ("w1", "w2", "w3"), ("w1", "w2", "w3"), ())
    runs = tuple(
        Run(arm, "SYN-N4" if arm in {"windows", "consolidated"} else arm,
            source.case_id, source_digest(source), oracle_digest(oracle), 2, True,
            tuple(findings if arm in {"windows", "consolidated"} else findings[:-1]),
            coverage if arm in {"windows", "consolidated"} else None,
            "RECONCILED", "0.25", 120, "SYN-measurement")
        for arm in ("windows", "consolidated", "direct_anthropic", "direct_openai")
    )
    return source, oracle, runs


def change(runs, arm="consolidated", **kwargs):
    return tuple(replace(r, **kwargs) if r.arm == arm else r for r in runs)


def metric(result, arm="consolidated"):
    return result["arms"][arm]


def score(case):
    return evaluate_case(*case)


def test_all_controls_and_two_direct_arms(case):
    out = score(case)
    assert out["verdict"] == "PASS"
    assert out["scope"] == "SYNTHETIC_COMPONENT_ONLY"
    assert out["acceptance_authorized"] is False
    assert metric(out)["critical_detected"] == 15
    assert metric(out)["critical_expected"] == 15
    assert metric(out)["citation_percent"] == "100.00"
    assert out["best_direct_critical_percent"] == "93.33"
    assert out["comparisons"]["consolidated"]["delta_critical_pp"] == "6.67"
    assert metric(out)["physical_pages"] == 3
    assert metric(out)["pages_with_text"] == 2
    assert metric(out)["n2_pages_represented"] == 2
    assert metric(out)["n2_projection_shape_percent"] == "100.00"


def test_below_ninety_exact_ratio(case):
    s, o, runs = case
    out = score((s, o, change(runs, findings=runs[1].findings[:-2])))
    assert out["verdict"] == "FAIL"
    assert metric(out)["critical_detected"] == 13
    assert metric(out)["critical_percent"] == "86.67"


def test_comparison_against_best_not_average(case):
    s, o, runs = case
    runs = change(runs, "direct_openai", findings=runs[1].findings)
    runs = change(runs, findings=runs[1].findings[:-1])
    out = score((s, o, runs))
    assert metric(out)["critical_percent"] == "93.33"
    assert out["verdict"] == "FAIL"
    assert "BELOW_BEST_DIRECT" in out["comparisons"]["consolidated"]["failures"]


@pytest.mark.parametrize("field,value", [
    ("revision_id", "SYN-REV-OLD"), ("page", 2), ("start", -1), ("end", 999999),
])
def test_wrong_occurrence_not_credited(case, field, value):
    s, o, runs = case
    f = runs[1].findings[0]
    c = f.citations[0]
    bad = replace(c, parts=(replace(c.parts[0], **{field: value}),))
    out = score((s, o, change(runs, findings=(replace(f, citations=(bad,)),) + runs[1].findings[1:])))
    assert out["verdict"] == "FAIL"
    assert metric(out)["citation_invalid"] == 1
    assert metric(out)["critical_detected"] == 14


def test_supporting_quote_checked_independently(case):
    s, o, runs = case
    f = runs[1].findings[0]
    primary = f.citations[0]
    support = replace(primary, role="SUPPORTING", text="Invented quotation.")
    out = score((s, o, change(runs, findings=(replace(f, citations=(primary, support)),) + runs[1].findings[1:])))
    assert out["verdict"] == "FAIL"
    assert metric(out)["citation_valid"] == 15
    assert metric(out)["citation_invalid"] == 1


def test_supporting_never_promoted_to_primary(case):
    s, o, runs = case
    f = runs[1].findings[0]
    out = score((s, o, change(runs, findings=(replace(f, citations=(replace(f.citations[0], role="SUPPORTING"),)),) + runs[1].findings[1:])))
    assert out["verdict"] == "FAIL"
    assert metric(out)["citation_structure_errors"] == 1


def test_wrong_figure_not_a_complete_control(case):
    s, o, runs = case
    rows = tuple(replace(c, facts=(replace(c.facts[0], required_literals=("110%",)),))
                 if c.control_id == min(CRITICAL_IDS) else c for c in o.controls)
    o = replace(o, controls=rows)
    runs = tuple(replace(r, oracle_sha256=oracle_digest(o)) for r in runs)
    out = score((s, o, runs))
    assert metric(out)["semantic_critical_detected"] == 15
    assert metric(out)["critical_detected"] == 14
    assert metric(out)["missing_figure_requirements"] == 1


def test_duplicate_obligation_and_false_positive_separate(case):
    s, o, runs = case
    f = runs[1].findings[0]
    dup = replace(f, finding_id="SYN-DUP")
    fp = replace(f, finding_id="SYN-FP", control_id="EPC-10", fact_key=None,
                 adjudication="FALSE_POSITIVE", review_status="REJECTED")
    out = score((s, o, change(runs, findings=runs[1].findings + (dup, fp))))
    m = metric(out)
    assert m["critical_detected"] == 15
    assert m["duplicate_findings"] == 1
    assert m["false_positives"] == 1
    assert m["review_rejected"] == 1
    assert m["false_positive_percent"] == "5.88"


def test_ambiguous_is_not_false_positive_or_match(case):
    s, o, runs = case
    f = replace(runs[1].findings[0], adjudication="AMBIGUOUS", adjudication_receipt=None)
    out = score((s, o, change(runs, findings=(f,) + runs[1].findings[1:])))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert metric(out)["unresolved_adjudications"] == 1
    assert metric(out)["false_positives"] == 0


def test_no_human_oracle_no_denominator(case):
    s, o, runs = case
    out = score((s, replace(o, approval_receipt=None), runs))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["arms"] == {}


def test_pending_oracle_control_cannot_disappear(case):
    s, o, runs = case
    controls = tuple(replace(c, state="PENDING", facts=()) if c.control_id == min(CRITICAL_IDS) else c for c in o.controls)
    out = score((s, replace(o, controls=controls), runs))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["arms"] == {}


def test_missing_direct_arm_not_zero(case):
    s, o, runs = case
    out = score((s, o, runs[:-1]))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["best_direct_critical_percent"] is None


def test_oracle_digest_and_pre_run_freeze(case):
    s, o, runs = case
    out = score((s, o, change(runs, "direct_openai", oracle_sha256=digest("other"))))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["best_direct_critical_percent"] is None
    out = score((s, o, change(runs, "direct_openai", run_sequence=1)))
    assert out["verdict"] == "NOT_EVALUABLE"


def test_declared_gap_not_silent_but_no_complete_pass(case):
    s, o, runs = case
    cov = replace(runs[1].coverage, examined=("w1", "w2"), declared_gaps=("w3",))
    runs = change(change(runs, "windows", coverage=cov), coverage=cov)
    out = score((s, o, runs))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert metric(out)["coverage"]["declared_gaps"] == 1
    assert metric(out)["coverage"]["silent_missing"] == 0


def test_silent_window_loss_is_failure(case):
    s, o, runs = case
    cov = replace(runs[1].coverage, examined=("w1", "w2"))
    runs = change(change(runs, "windows", coverage=cov), coverage=cov)
    out = score((s, o, runs))
    assert out["verdict"] == "FAIL"
    assert metric(out)["coverage"]["silent_missing"] == 1


def test_conflicting_window_accounting_blocks(case):
    s, o, runs = case
    cov = replace(runs[1].coverage, declared_gaps=("w2",))
    out = score((s, o, change(change(runs, "windows", coverage=cov), coverage=cov)))
    assert out["verdict"] == "NOT_EVALUABLE"


def test_unknown_cost_and_latency_not_zero(case):
    s, o, runs = case
    out = score((s, o, change(runs, cost_state="UNKNOWN", cost_usd=None, elapsed_ms=None)))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert metric(out)["cost_usd"] is None
    assert metric(out)["elapsed_ms"] is None


def test_exact_decimal_and_latency(case):
    out = score(case)
    assert metric(out)["cost_usd"] == "0.25"
    assert metric(out)["elapsed_ms"] == 120


def test_different_source_or_window_receipt_blocks(case):
    s, o, runs = case
    out = score((s, o, change(runs, source_sha256=digest("other source"))))
    assert out["verdict"] == "NOT_EVALUABLE"
    out = score((s, o, change(runs, coverage=replace(runs[1].coverage, receipt_id="OTHER"))))
    assert out["verdict"] == "NOT_EVALUABLE"


def test_duplicate_finding_identifier_not_silently_deduplicated(case):
    s, o, runs = case
    out = score((s, o, change(runs, findings=runs[1].findings + (runs[1].findings[0],))))
    assert out["verdict"] == "NOT_EVALUABLE"


def test_non_synthetic_scope_denied(case):
    s, o, runs = case
    out = score((replace(s, scope="PRIVATE"), o, runs))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["arms"] == {}


def test_invariant_under_order_of_findings_and_arms(case):
    s, o, runs = case
    permuted = tuple(replace(r, findings=tuple(reversed(r.findings))) for r in reversed(runs))
    assert score(case) == score((s, o, permuted))


@pytest.mark.parametrize("variant", ["gap", "empty_page", "bad_hash", "no_receipt"])
def test_projection_coverage_not_inferred_from_physical_page_count(case, variant):
    s, o, runs = case
    doc = s.documents[0]
    first, last = doc.projection_spans
    if variant == "gap":
        doc = replace(doc, projection_spans=(first, replace(last, start=last.start + 1)))
    elif variant == "empty_page":
        doc = replace(doc, projection_spans=(first, replace(last, page=2)))
    elif variant == "bad_hash":
        doc = replace(doc, n2_sha256=digest("other"))
    else:
        doc = replace(doc, projection_receipt="")
    s = replace(s, documents=(doc,))
    out = score((s, o, runs))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert "N2_PROJECTION_COVERAGE_INVALID" in out["blockers"]


def rebind(source, oracle, runs):
    oracle = replace(oracle, source_sha256=source_digest(source))
    runs = tuple(replace(r, source_sha256=source_digest(source),
                         oracle_sha256=oracle_digest(oracle)) for r in runs)
    return source, oracle, runs


def test_observed_only_page_does_not_certify_original_literal(case):
    s, o, runs = case
    doc = s.documents[0]
    doc = replace(doc, pages=(replace(doc.pages[0], original_verified=False),) + doc.pages[1:])
    s, o, runs = rebind(replace(s, documents=(doc,)), o, runs)
    out = score((s, o, runs))
    assert out["verdict"] == "FAIL"
    assert metric(out)["citation_invalid"] == 8


def test_multiple_facts_of_one_control_need_all_facts(case):
    s, o, runs = case
    row = min(CRITICAL_IDS)
    controls = tuple(replace(c, facts=c.facts + (Fact("F-extra", ("SYN-DOC",)),))
                     if c.control_id == row else c for c in o.controls)
    o = replace(o, controls=controls)
    s, o, runs = rebind(s, o, runs)
    out = score((s, o, runs))
    assert metric(out)["critical_detected"] == 14
    assert metric(out)["semantic_critical_detected"] == 14


def test_multidocument_fact_requires_evidence_from_both_sources(case):
    s, o, runs = case
    # Interface-only toy source; not the G3 multidocument acceptance fixture.
    text = "Synthetic annex: matching cap 10%."
    annex = SourceDocument(
        "SYN-ANNEX", "SYN-ANNEX-REV", digest("annex-blob"), digest(text), digest(text),
        1, (Page(1, text, True),), "SYN-annex-proof", text,
        (ProjectionSpan(1, 0, len(text)),), "SYN-annex-N2-proof",
    )
    source = replace(s, documents=s.documents + (annex,))
    row = min(CRITICAL_IDS)
    controls = tuple(
        replace(c, facts=(replace(c.facts[0], required_documents=("SYN-DOC", "SYN-ANNEX")),))
        if c.control_id == row else c for c in o.controls
    )
    source, oracle, runs = rebind(source, replace(o, controls=controls), runs)
    initial = score((source, oracle, runs))
    assert metric(initial)["critical_detected"] == 14
    assert metric(initial)["missing_source_requirements"] == 1
    f = runs[1].findings[0]
    supporting = Citation("SUPPORTING", text, (QuotePart("SYN-ANNEX", "SYN-ANNEX-REV", 1, 0, len(text)),))
    revised = replace(f, citations=f.citations + (supporting,))
    out = score((source, oracle, change(runs, findings=(revised,) + runs[1].findings[1:])))
    assert metric(out)["critical_detected"] == 15
    assert metric(out)["missing_source_requirements"] == 0


def test_partial_numeric_token_does_not_satisfy_oracle(case):
    s, o, runs = case
    row = min(CRITICAL_IDS)
    controls = tuple(replace(c, facts=(replace(c.facts[0], required_literals=("0%",)),))
                     if c.control_id == row else c for c in o.controls)
    s, o, runs = rebind(s, replace(o, controls=controls), runs)
    out = score((s, o, runs))
    assert metric(out)["missing_figure_requirements"] == 1


@pytest.mark.parametrize("cost", ["NaN", "-1", "1e999999", "Infinity"])
def test_invalid_or_unbounded_money_not_reported_as_reconciled(case, cost):
    s, o, runs = case
    out = score((s, o, change(runs, cost_usd=cost)))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert metric(out)["cost_usd"] is None
