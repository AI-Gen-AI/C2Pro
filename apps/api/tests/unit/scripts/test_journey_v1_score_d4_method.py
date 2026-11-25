"""B4 LV-B4-01/02/03 delta only. All evidence synthetic and in memory."""
from dataclasses import replace
from hashlib import sha256

import pytest

from scripts.journey_v1_score_d4 import (
    ARMS,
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
    oracle_digest,
    source_digest,
)
from scripts.journey_v1_score_d4_method import (
    ClaimRecord,
    ConsolidationReceipt,
    ExpectedAnchor,
    FactEvidence,
    MatchReceipt,
    MeasurementReceipt,
    MemberLink,
    MethodOracle,
    OccurrenceLink,
    RunEvidence,
    evaluate_method_case,
    finding_digest,
    measurement_digest,
    method_oracle_digest,
    output_digest,
)


def digest(s):
    return sha256(s.encode("utf-8")).hexdigest()


def document(key, pages):
    text = "".join(pages)
    spans, pos = [], 0
    for i, page in enumerate(pages, 1):
        if page:
            spans.append(ProjectionSpan(i, pos, pos + len(page)))
            pos += len(page)
    return SourceDocument(
        key, key + "-REV", digest(key + "-blob"), digest(text), digest(text), len(pages),
        tuple(Page(i, p, True) for i, p in enumerate(pages, 1)),
        "SYN-proof-" + key, text, tuple(spans), "SYN-n2-" + key,
    )


def anchor(doc, key, page, text, requirements, occurrence=0):
    start = -1
    for _ in range(occurrence + 1):
        start = doc.pages[page - 1].text.index(text, start + 1)
    return ExpectedAnchor(key, "SYN-clause-" + key, text, (
        QuotePart(doc.document_id, doc.revision_id, page, start, start + len(text)),
    ), requirements)


def bind(e, spec, anchors_by_finding=None, usage=None):
    if anchors_by_finding is None:
        anchors_by_finding = {r.finding_id: r.anchors for r in e.adjudications}
    if usage is None:
        usage = e.run.cost_state == "RECONCILED"
    claims = {c.finding_id: c for c in e.claims}
    receipts = tuple(MatchReceipt(
        f.adjudication_receipt, "SYN-independent-reviewer", "SYN reason", output_digest(e),
        method_oracle_digest(spec), f.finding_id, finding_digest(f, claims[f.finding_id]),
        f.adjudication, f.fact_key, anchors_by_finding[f.finding_id],
    ) for f in e.run.findings)
    return replace(e, adjudications=receipts, measurement=MeasurementReceipt(
        e.run.measurement_receipt, measurement_digest(e, usage), usage,
    ))


def lineage(raw, final, members=None, links=None):
    if members is None:
        members = tuple(MemberLink(f.finding_id, f.finding_id) for f in raw.run.findings)
    if links is None:
        links = tuple(OccurrenceLink(f.finding_id, i, f.finding_id, i)
                      for f in raw.run.findings for i in range(len(f.citations)))
    return ConsolidationReceipt("SYN-lineage", output_digest(raw), output_digest(final), members, links)


@pytest.fixture
def sample():
    ids = sorted(CRITICAL_IDS)[:10]
    texts = {i: f"Synthetic obligation {i}: cap {i + 10}%." for i in ids}
    # A real repeated string on another physical page is not the expected occurrence.
    doc = document("SYN-DOC", ["\n".join(texts.values()) + "\n" + texts[ids[0]], "", texts[ids[0]]])
    annex_text = "Synthetic annex: other cap 11%; actual cap 90%."
    annex = document("SYN-ANNEX", [annex_text])
    source = SourceBundle("SYN-CASE", (doc, annex))
    anchors = {i: anchor(doc, f"A{i}", 1, texts[i], (f"{i+10}%",)) for i in ids}
    controls = tuple(Control(
        i, i in CRITICAL_IDS, "PRESENT" if i in ids else "ABSENT",
        (Fact(f"F{i}", (doc.document_id,), (f"{i+10}%",)),) if i in ids else (),
    ) for i in range(1, 21))
    oracle = Oracle(source.case_id, source_digest(source), "SYN-oracle-approval", 1, controls)
    spec = MethodOracle(oracle, tuple(FactEvidence(
        f"F{i}", f"Synthetic independently adjudicated obligation {i}", (anchors[i],),
    ) for i in ids))
    coverage = WindowCoverage("SYN-C0", ("w1", "w2", "w3"), ("w1", "w2", "w3"), ())
    arms = []
    for arm in ARMS:
        pipeline = arm in ARMS[:2]
        run_id = "SYN-N4" if pipeline else arm
        findings = tuple(Finding(
            f"R{i}", i, "MATCH", f"SYN-{arm}-decision-{i}", f"F{i}",
            (Citation("PRIMARY", anchors[i].literal, anchors[i].parts),), "CONFIRMED",
        ) for i in (ids if pipeline else ids[:-2]))
        run = Run(
            arm, run_id, source.case_id, source_digest(source), oracle_digest(oracle),
            2, True, findings, coverage if pipeline else None, "RECONCILED", "0.25", 120,
            f"SYN-measurement-{run_id}",
        )
        claims = tuple(ClaimRecord(f.finding_id, f"Synthetic claim for {f.fact_key}") for f in findings)
        e = RunEvidence(run, digest(run_id + "-config"), method_oracle_digest(spec), 1,
                        "SYN-producer-" + run_id, "SYN-output-" + arm, claims)
        arms.append(bind(e, spec, {f.finding_id: (anchors[int(f.fact_key[1:])].anchor_id,) for f in findings}))
    return source, spec, tuple(arms)


def replace_arm(arms, index, e):
    return arms[:index] + (e,) + arms[index+1:]


def edit(e, spec, findings=None, mapping=None, **changes):
    run = replace(e.run, **changes)
    if findings is not None:
        run = replace(run, findings=tuple(findings))
    previous = {c.finding_id: c for c in e.claims}
    claims = tuple(previous.get(f.finding_id, ClaimRecord(
        f.finding_id, f"Synthetic claim for {f.fact_key}")) for f in run.findings)
    e = replace(e, run=run, claims=claims)
    if mapping is None:
        existing = {r.finding_id: r.anchors for r in e.adjudications}
        mapping = {f.finding_id: existing[f.finding_id] for f in run.findings}
    return bind(e, spec, mapping)


def rebind_all(source, spec, arms):
    return tuple(bind(replace(
        e, method_oracle_sha256=method_oracle_digest(spec),
        run=replace(e.run, source_sha256=source_digest(source), oracle_sha256=oracle_digest(spec.oracle)),
    ), spec) for e in arms)


def score(source, spec, arms, receipt=None):
    if receipt is None:
        receipt = lineage(*arms[:2])
    return evaluate_method_case(source, spec, arms, receipt)


def test_exact_ten_critical_denominator_and_independent_directs(sample):
    out = score(*sample)
    assert out["verdict"] == "PASS"
    assert out["acceptance_authorized"] is False
    assert out["arms"]["consolidated"]["critical_expected"] == 10
    assert out["best_direct_qualified_percent"] == "80.00"
    assert out["reconciled_total_usd"] == "0.75"
    assert len(out["unique_executions"]) == 3


@pytest.mark.parametrize("n,expected,percent", [(9, "PASS", "90.00"), (8, "FAIL", "80.00")])
def test_exact_9_of_10_and_8_of_10(sample, n, expected, percent):
    s, spec, arms = sample
    arms = tuple(edit(e, spec, e.run.findings[:n]) if i < 2 else e for i, e in enumerate(arms))
    out = score(s, spec, arms)
    assert out["verdict"] == expected
    m = out["arms"]["consolidated"]
    assert m["qualified_critical_percent"] == percent
    assert m["critical_qualified_tp"] == n
    assert m["critical_qualified_fn"] == 10-n
    assert m["control_fn"] == 10-n


def test_exact_9_of_10_still_fails_against_better_direct(sample):
    s, spec, arms = sample
    direct = arms[3]
    more = tuple(replace(f, adjudication_receipt=f"SYN-direct-extra-{f.finding_id}") for f in arms[0].run.findings)
    mapping = {f.finding_id: (f"A{int(f.fact_key[1:])}",) for f in more}
    direct = edit(direct, spec, more, mapping)
    arms = replace_arm(arms, 3, direct)
    arms = tuple(edit(e, spec, e.run.findings[:9]) if i < 2 else e for i, e in enumerate(arms))
    assert score(s, spec, arms)["verdict"] == "FAIL"


def wrong_page(e, spec, source):
    f = e.run.findings[0]
    c = f.citations[0]
    wrong = replace(c, parts=(replace(c.parts[0], page=3, start=0, end=len(c.text)),))
    return edit(e, spec, (replace(f, citations=(wrong,)),) + e.run.findings[1:])


def test_literal_repeated_elsewhere_semantic_but_not_qualified(sample):
    s, spec, arms = sample
    arms = tuple(wrong_page(e, spec, s) if i < 2 else e for i, e in enumerate(arms))
    out = score(s, spec, arms)
    m = out["arms"]["consolidated"]
    assert m["critical_semantic_tp"] == 10
    assert m["critical_qualified_tp"] == 9
    assert m["citations_invalid_original"] == 0
    assert m["citations_wrong_expected_anchor"] == 1
    assert m["missing_expected_anchors"] == 1
    assert out["verdict"] == "FAIL"


def test_semantic_direct_advantage_not_hidden_by_bad_direct_cites(sample):
    s, spec, arms = sample
    # Direct has 10 independently matched facts but one authentic wrong occurrence.
    direct = arms[3]
    more = tuple(replace(f, adjudication_receipt=f"SYN-direct-sem-{f.finding_id}") for f in arms[0].run.findings)
    mapping = {f.finding_id: (f"A{int(f.fact_key[1:])}",) for f in more}
    direct = wrong_page(edit(direct, spec, more, mapping), spec, s)
    arms = replace_arm(arms, 3, direct)
    arms = tuple(edit(e, spec, e.run.findings[:9]) if i < 2 else e for i, e in enumerate(arms))
    out = score(s, spec, arms)
    assert out["verdict"] == "PASS"
    assert out["best_direct_qualified_percent"] == "90.00"
    assert out["best_direct_semantic_percent"] == "100.00"
    assert out["comparisons"]["consolidated"]["semantic_below_best"] is True
    assert out["comparisons"]["consolidated"]["delta_semantic_pp"] == "-10.00"


@pytest.mark.parametrize("field,value", [
    ("reviewer_id", "SYN-producer-SYN-N4"), ("reviewer_id", "SYN-producer-direct_openai"),
    ("finding_sha256", "wrong"), ("output_sha256", "wrong"), ("oracle_sha256", "wrong"),
    ("receipt_id", "wrong"),
])
def test_adjudication_exact_binding_and_independence(sample, field, value):
    s, spec, arms = sample
    e = arms[1]
    bad = replace(e.adjudications[0], **{field: value})
    e = replace(e, adjudications=(bad,) + e.adjudications[1:])
    arms = replace_arm(arms, 1, e)
    out = score(s, spec, arms)
    assert out["verdict"] == "NOT_EVALUABLE"
    assert any("ADJUDICATION_RECEIPT_UNBOUND_OR_NOT_INDEPENDENT" in x for x in out["blockers"])


def test_claim_changed_after_independent_review(sample):
    s, spec, arms = sample
    e = arms[1]
    e = replace(e, claims=(replace(e.claims[0], claim="Different synthetic obligation"),) + e.claims[1:])
    out = score(s, spec, replace_arm(arms, 1, e))
    assert out["verdict"] == "NOT_EVALUABLE"


def test_method_oracle_frozen_identity_is_bound_to_run(sample):
    s, spec, arms = sample
    changed = replace(spec.facts[0], obligation="Changed after run")
    spec = replace(spec, facts=(changed,) + spec.facts[1:])
    out = score(s, spec, arms)
    assert out["verdict"] == "NOT_EVALUABLE"
    assert any("RUN_PROVENANCE_INVALID" in b for b in out["blockers"])


def with_two_anchors(s, spec, arms):
    # Same fact has a second clause with a different figure in another document.
    fact = spec.facts[0]
    annex = s.documents[1]
    second = anchor(annex, "A-extra", 1, annex.pages[0].text, ("90%",))
    spec = replace(spec, facts=(replace(fact, anchors=fact.anchors + (second,)),) + spec.facts[1:])
    arms = rebind_all(s, spec, arms)
    return s, spec, arms, second


def test_wrong_figure_assigned_to_wrong_source_is_not_qualified(sample):
    s, spec, arms, second = with_two_anchors(*sample)
    # The figure 11% is present in both documents, but the expected annex
    # occurrence has 90%. A global numeric match is insufficient.
    e = arms[1]
    f = e.run.findings[0]
    annex_wrong = Citation("SUPPORTING", "11%", (
        replace(second.parts[0], start=s.documents[1].pages[0].text.index("11%"),
                end=s.documents[1].pages[0].text.index("11%")+3),
    ))
    mapping = {r.finding_id: r.anchors for r in e.adjudications}
    mapping[f.finding_id] += (second.anchor_id,)
    e = edit(e, spec, (replace(f, citations=f.citations + (annex_wrong,)),) + e.run.findings[1:], mapping)
    out = score(s, spec, replace_arm(arms, 1, e))
    assert out["arms"]["consolidated"]["citations_wrong_expected_anchor"] == 1
    assert out["arms"]["consolidated"]["critical_qualified_tp"] == 9
    assert out["verdict"] != "PASS"


def test_expected_figure_in_wrong_oracle_anchor_blocks_denominator(sample):
    s, spec, arms, second = with_two_anchors(*sample)
    bad = replace(second, requirements=("777%",))
    spec = replace(spec, facts=(replace(spec.facts[0], anchors=(spec.facts[0].anchors[0], bad)),) + spec.facts[1:])
    out = score(s, spec, arms)
    assert out["verdict"] == "NOT_EVALUABLE"
    assert "EXPECTED_REQUIREMENT_WRONG_SOURCE" in out["blockers"]


def test_missing_supporting_anchor_remains_in_denominator(sample):
    s, spec, arms, _ = with_two_anchors(*sample)
    out = score(s, spec, arms)
    m = out["arms"]["consolidated"]
    assert m["missing_expected_anchors"] == 1
    assert m["citations_published"] == 10
    assert m["citation_denominator"] == 11
    assert m["citation_percent"] == "90.91"
    assert out["verdict"] == "FAIL"


def test_legitimate_union_can_qualify_consolidated_without_raw_integrity_loss(sample):
    s, spec, arms, second = with_two_anchors(*sample)
    raw, final = arms[:2]
    # Make TWO facts partial in raw to force 8/10; each union preserves both
    # independent original anchors and roles. Use the same annex for fact two.
    other = replace(second, anchor_id="A-extra-two", clause_id="SYN-clause-extra-two")
    spec = replace(spec, facts=(spec.facts[0], replace(spec.facts[1], anchors=spec.facts[1].anchors+(other,))) + spec.facts[2:])
    arms = rebind_all(s, spec, arms)
    raw, final = arms[:2]
    raw_rows, final_rows = list(raw.run.findings), list(final.run.findings)
    rm = {r.finding_id: r.anchors for r in raw.adjudications}
    fm = {r.finding_id: r.anchors for r in final.adjudications}
    members, links = [], []
    for i, f in enumerate(raw.run.findings):
        members.append(MemberLink(f.finding_id, f.finding_id))
        links.append(OccurrenceLink(f.finding_id, 0, f.finding_id, 0))
        if i < 2:
            extra = (second, other)[i]
            dup = replace(f, finding_id=f.finding_id+"-extra", adjudication_receipt="SYN-extra-"+f.finding_id,
                          citations=(Citation("PRIMARY", extra.literal, extra.parts),))
            raw_rows.append(dup)
            rm[dup.finding_id] = (extra.anchor_id,)
            final_rows[i] = replace(final_rows[i], citations=final_rows[i].citations+(
                Citation("SUPPORTING", extra.literal, extra.parts),))
            fm[f.finding_id] += (extra.anchor_id,)
            members.append(MemberLink(dup.finding_id, f.finding_id))
            links.append(OccurrenceLink(dup.finding_id, 0, f.finding_id, 1))
    raw = edit(raw, spec, raw_rows, rm)
    final = edit(final, spec, final_rows, fm)
    arms = (raw, final, *arms[2:])
    out = score(s, spec, arms, lineage(raw, final, tuple(members), tuple(links)))
    assert out["comparisons"]["windows"]["verdict"] == "FAIL"
    assert out["arms"]["windows"]["qualified_critical_percent"] == "80.00"
    assert out["arms"]["windows"]["missing_expected_anchors"] == 0
    assert out["arms"]["consolidated"]["qualified_critical_percent"] == "100.00"
    assert out["verdict"] == "PASS"


@pytest.mark.parametrize("mode", ["missing_member", "missing_occurrence", "wrong_mapping", "wrong_digest"])
def test_lineage_missing_or_changed_occurrence_blocks_pass(sample, mode):
    s, spec, arms = sample
    r = lineage(*arms[:2])
    if mode == "missing_member":
        r = replace(r, members=r.members[:-1])
    elif mode == "missing_occurrence":
        r = replace(r, occurrences=r.occurrences[:-1])
    elif mode == "wrong_mapping":
        r = replace(r, occurrences=(replace(r.occurrences[0], final_finding_id=r.occurrences[1].final_finding_id),) + r.occurrences[1:])
    else:
        r = replace(r, raw_output_sha256=digest("wrong"))
    assert score(s, spec, arms, r)["verdict"] == "NOT_EVALUABLE"


@pytest.mark.parametrize("field,value", [("config_sha256", digest("other-config")), ("generation", 2)])
def test_same_run_but_different_config_or_generation_blocks(sample, field, value):
    s, spec, arms = sample
    e = bind(replace(arms[1], **{field: value}), spec)
    out = score(s, spec, replace_arm(arms, 1, e))
    assert "PIPELINE_EXECUTION_OR_LEDGER_MISMATCH" in out["blockers"]
    assert out["verdict"] == "NOT_EVALUABLE"


def test_known_silent_loss_preserved_when_gap_is_also_declared(sample):
    s, spec, arms = sample
    coverage = replace(arms[0].run.coverage, examined=("w1",), declared_gaps=("w2",))
    arms = tuple(edit(e, spec, coverage=coverage) if i < 2 else e for i, e in enumerate(arms))
    out = score(s, spec, arms)
    assert out["verdict"] == "NOT_EVALUABLE"
    assert "consolidated:SILENT_WINDOW_LOSS" in out["known_failures"]
    assert out["arms"]["consolidated"]["coverage"]["silent_missing"] == 1


@pytest.mark.parametrize("state,amount", [("ESTIMATED", "0.70"), ("UNKNOWN", None)])
def test_estimated_and_unknown_never_reconciled_or_zero(sample, state, amount):
    s, spec, arms = sample
    arms = tuple(edit(e, spec, cost_state=state, cost_usd=amount) if i < 2 else e for i,e in enumerate(arms))
    out = score(s, spec, arms)
    m = out["unique_executions"]["SYN-N4"]
    assert m["cost_state"] == state
    assert m["reconciled_cost_usd"] is None
    assert m["estimated_cost_usd"] == amount
    assert out["reconciled_total_usd"] is None
    assert out["quality_verdict"] == "PASS"
    assert out["verdict"] == "NOT_EVALUABLE"


def test_pipeline_measurement_disagreement_not_summed(sample):
    s, spec, arms = sample
    arms = replace_arm(arms, 1, edit(arms[1], spec, cost_usd="0.50", elapsed_ms=121))
    out = score(s, spec, arms)
    assert "PIPELINE_MEASUREMENT_DIVERGENCE" in out["measurement_blockers"]
    assert out["reconciled_total_usd"] is None


def test_reconciled_flag_without_usage_receipt_is_not_cost(sample):
    s, spec, arms = sample
    e = bind(arms[3], spec, usage=False)
    out = score(s, spec, replace_arm(arms, 3, e))
    assert out["unique_executions"][e.run.run_id]["reconciled_cost_usd"] is None
    assert out["verdict"] == "NOT_EVALUABLE"


def test_ambiguous_fact_blocks_without_invented_false_positive(sample):
    s, spec, arms = sample
    e = arms[1]
    f = replace(e.run.findings[0], adjudication="AMBIGUOUS", fact_key=None)
    m = {r.finding_id: r.anchors for r in e.adjudications}
    m[f.finding_id] = (None,)
    e = edit(e, spec, (f,) + e.run.findings[1:], m)
    out = score(s, spec, replace_arm(arms, 1, e))
    assert out["verdict"] == "NOT_EVALUABLE"
    assert out["arms"]["consolidated"]["false_positives"] == 0
    assert out["arms"]["consolidated"]["unresolved"] == 1


def test_fp_rate_is_adjudicated_proportion_and_noise_separate(sample):
    s, spec, arms = sample
    e = arms[1]
    f = replace(e.run.findings[0], finding_id="FP", adjudication="FALSE_POSITIVE",
                fact_key=None, adjudication_receipt="SYN-FP-adjudication", review_status="REJECTED")
    m = {r.finding_id: r.anchors for r in e.adjudications}
    m["FP"] = (None,)
    e = edit(e, spec, e.run.findings+(f,), m)
    out = score(s, spec, replace_arm(arms, 1, e))
    metrics = out["arms"]["consolidated"]
    assert metrics["false_positives"] == 1
    assert metrics["fp_among_adjudicated_percent"] == "9.09"
    assert metrics["review_rejected"] == 1


def test_zero_or_pending_denominator_not_evaluable(sample):
    s, spec, arms = sample
    pending = tuple(replace(c, state="PENDING", facts=()) if c.state == "PRESENT" else c for c in spec.oracle.controls)
    spec = replace(spec, oracle=replace(spec.oracle, controls=pending))
    assert score(s, spec, arms)["verdict"] == "NOT_EVALUABLE"


def test_reordering_findings_receipts_and_arms_is_deterministic(sample):
    s, spec, arms = sample
    original = score(s, spec, arms)
    permuted = tuple(replace(e, run=replace(e.run, findings=tuple(reversed(e.run.findings))),
                             claims=tuple(reversed(e.claims)), adjudications=tuple(reversed(e.adjudications)))
                     for e in reversed(arms))
    assert evaluate_method_case(s, spec, permuted, lineage(*arms[:2])) == original


def test_same_page_repeated_clause_cannot_reuse_anchor(sample):
    s, spec, arms = sample
    edited = []
    for e in arms[:2]:
        f = e.run.findings[0]
        c = f.citations[0]
        start = s.documents[0].pages[0].text.rindex(c.text)
        wrong = replace(c, parts=(replace(c.parts[0], start=start, end=start+len(c.text)),))
        edited.append(edit(e, spec, (replace(f, citations=(wrong,)),) + e.run.findings[1:]))
    out = score(s, spec, (*edited, *arms[2:]))
    m = out["arms"]["consolidated"]
    assert m["citations_invalid_original"] == 0
    assert m["citations_wrong_expected_anchor"] == 1
    assert m["critical_semantic_tp"] == 10
    assert m["critical_qualified_tp"] == 9
    assert out["verdict"] == "FAIL"


def add_supporting(e, spec, second):
    f = e.run.findings[0]
    m = {r.finding_id: r.anchors for r in e.adjudications}
    m[f.finding_id] += (second.anchor_id,)
    f = replace(f, citations=f.citations+(Citation("SUPPORTING", second.literal, second.parts),))
    return edit(e, spec, (f,) + e.run.findings[1:], m)


def test_consolidation_cannot_drop_independently_verified_supporting(sample):
    s, spec, arms, second = with_two_anchors(*sample)
    raw = add_supporting(arms[0], spec, second)
    final = arms[1]
    arms = (raw, final, *arms[2:])
    r = lineage(raw, final)
    # Removing the dangling mapping must still expose the missing raw occurrence.
    r = replace(r, occurrences=tuple(x for x in r.occurrences if x.raw_index != 1))
    out = score(s, spec, arms, r)
    assert "CONSOLIDATION_OCCURRENCES_LOST_OR_ADDED" in out["blockers"]
    assert out["arms"]["consolidated"]["missing_expected_anchors"] == 1
    assert "consolidated:CITATION_RIGOR_FAILED" in out["known_failures"]
    assert out["verdict"] == "NOT_EVALUABLE"


def test_raw_supporting_cannot_be_promoted_even_when_both_cites_are_literal(sample):
    s, spec, arms, second = with_two_anchors(*sample)
    raw = add_supporting(arms[0], spec, second)
    final = add_supporting(arms[1], spec, second)
    f = final.run.findings[0]
    flipped = (replace(f.citations[0], role="SUPPORTING"), replace(f.citations[1], role="PRIMARY"))
    final = edit(final, spec, (replace(f, citations=flipped),) + final.run.findings[1:])
    out = score(s, spec, (raw, final, *arms[2:]), lineage(raw, final))
    assert out["arms"]["windows"]["citation_percent"] == "100.00"
    assert out["arms"]["consolidated"]["citation_percent"] == "100.00"
    assert "CONSOLIDATION_OCCURRENCE_ALTERED_OR_PROMOTED" in out["blockers"]
    assert out["verdict"] == "NOT_EVALUABLE"


def test_legitimate_duplicate_dedup_preserves_both_raw_members(sample):
    s, spec, arms = sample
    raw, final = arms[:2]
    f = raw.run.findings[0]
    duplicate = replace(f, finding_id=f.finding_id+"-duplicate", adjudication_receipt="SYN-duplicate")
    mapping = {r.finding_id: r.anchors for r in raw.adjudications}
    mapping[duplicate.finding_id] = mapping[f.finding_id]
    raw = edit(raw, spec, raw.run.findings+(duplicate,), mapping)
    members = tuple(MemberLink(x.finding_id, x.finding_id) for x in final.run.findings)
    members += (MemberLink(duplicate.finding_id, f.finding_id),)
    links = tuple(OccurrenceLink(x.finding_id, 0, x.finding_id, 0) for x in final.run.findings)
    links += (OccurrenceLink(duplicate.finding_id, 0, f.finding_id, 0),)
    out = score(s, spec, (raw, final, *arms[2:]), lineage(raw, final, members, links))
    assert out["arms"]["windows"]["duplicates"] == 1
    assert out["arms"]["consolidated"]["duplicates"] == 0
    assert out["arms"]["consolidated"]["critical_qualified_tp"] == 10
    assert out["verdict"] == "PASS"


def test_empty_primary_is_not_removed_from_citation_denominator(sample):
    s, spec, arms = sample
    changed = []
    for e in arms[:2]:
        f = e.run.findings[0]
        mapping = {r.finding_id: r.anchors for r in e.adjudications}
        mapping[f.finding_id] = ()
        changed.append(edit(e, spec, (replace(f, citations=()),)+e.run.findings[1:], mapping))
    out = score(s, spec, (*changed, *arms[2:]))
    m = out["arms"]["consolidated"]
    assert m["missing_primary"] == 1
    assert m["missing_expected_anchors"] == 1
    assert m["citations_verified"] == 9
    assert m["citation_denominator"] == 11
    assert out["verdict"] == "FAIL"


def test_no_present_critical_controls_cannot_pass(sample):
    s, spec, arms = sample
    controls = tuple(replace(c, state="ABSENT", facts=()) for c in spec.oracle.controls)
    spec = replace(spec, oracle=replace(spec.oracle, controls=controls), facts=())
    out = score(s, spec, arms)
    assert out["verdict"] == "NOT_EVALUABLE"
    assert "NO_POSITIVE_CRITICAL_DENOMINATOR" in out["blockers"]


def test_cost_receipt_usage_flag_cannot_be_replayed(sample):
    s, spec, arms = sample
    e = arms[3]
    e = replace(e, measurement=replace(e.measurement, usage_reconciled=False))
    out = score(s, spec, replace_arm(arms, 3, e))
    assert "direct_openai:MEASUREMENT_RECEIPT_UNBOUND" in out["measurement_blockers"]
    assert out["reconciled_total_usd"] is None
