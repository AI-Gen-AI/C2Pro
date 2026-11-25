"""B4 methodological delta: strict synthetic v2, no real authority or adapters.

The accepted v1 component and its tests remain untouched. Only this entrypoint
checks the additional methodological receipts. Receipt IDs and independent
reviewer labels in this module are synthetic structural evidence, not proof
of a human signature, real source provenance, C0 completeness or authorization.
All inputs are supplied in memory. No network, storage, corpus or model calls.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any

from scripts.journey_v1_score_d4 import (
    ARMS,
    CRITICAL_THRESHOLD,
    DIRECT_ARMS,
    Citation,
    Finding,
    Oracle,
    QuotePart,
    Run,
    SourceBundle,
    _canonical_digest,
    _contains_literal,
    _control_id,
    _coverage_metrics,
    _hash,
    _oracle_errors,
    _percent,
    _ratio,
    _source_errors,
    _token,
    _unique_tokens,
    _verify_citation,
    oracle_digest,
    source_digest,
)


@dataclass(frozen=True)
class ExpectedAnchor:
    anchor_id: str
    clause_id: str
    literal: str
    parts: tuple[QuotePart, ...]
    # Requirements are tied to THIS source occurrence, not global substring hits.
    requirements: tuple[str, ...] = ()


@dataclass(frozen=True)
class FactEvidence:
    fact_key: str
    obligation: str
    anchors: tuple[ExpectedAnchor, ...]


@dataclass(frozen=True)
class MethodOracle:
    oracle: Oracle
    facts: tuple[FactEvidence, ...]


@dataclass(frozen=True)
class ClaimRecord:
    finding_id: str
    # Exact canonical claim supplied by synthetic producer; never normalized here.
    claim: str


@dataclass(frozen=True)
class MatchReceipt:
    receipt_id: str
    reviewer_id: str
    rationale: str
    output_sha256: str
    oracle_sha256: str
    finding_id: str
    finding_sha256: str
    decision: str
    fact_key: str | None
    # One binding per published citation, in original order.
    anchors: tuple[str | None, ...]


@dataclass(frozen=True)
class MeasurementReceipt:
    receipt_id: str
    payload_sha256: str
    usage_reconciled: bool


@dataclass(frozen=True)
class RunEvidence:
    run: Run
    config_sha256: str
    method_oracle_sha256: str
    generation: int
    producer_id: str
    output_receipt: str
    claims: tuple[ClaimRecord, ...]
    adjudications: tuple[MatchReceipt, ...] = ()
    measurement: MeasurementReceipt | None = None


@dataclass(frozen=True)
class MemberLink:
    raw_finding_id: str
    final_finding_id: str


@dataclass(frozen=True)
class OccurrenceLink:
    raw_finding_id: str
    raw_index: int
    final_finding_id: str
    final_index: int


@dataclass(frozen=True)
class ConsolidationReceipt:
    receipt_id: str
    raw_output_sha256: str
    final_output_sha256: str
    members: tuple[MemberLink, ...]
    occurrences: tuple[OccurrenceLink, ...]


def method_oracle_digest(spec: MethodOracle) -> str:
    return _canonical_digest(
        "b4-method-oracle-v2",
        {"oracle": asdict(spec.oracle), "facts": [asdict(f) for f in sorted(spec.facts, key=lambda f: f.fact_key)]},
    )


def finding_digest(finding: Finding, claim: ClaimRecord) -> str:
    return _canonical_digest("b4-method-finding-v2", {"finding": asdict(finding), "claim": asdict(claim)})


def execution_digest(evidence: RunEvidence) -> str:
    run = evidence.run
    return _canonical_digest("b4-method-execution-v2", {
        "run_id": run.run_id, "case_id": run.case_id, "source": run.source_sha256,
        "oracle": run.oracle_sha256, "method_oracle": evidence.method_oracle_sha256,
        "sequence": run.run_sequence,
        "config": evidence.config_sha256, "generation": evidence.generation,
        "producer": evidence.producer_id,
    })


def output_digest(evidence: RunEvidence) -> str:
    run = asdict(evidence.run)
    run["findings"] = sorted(run["findings"], key=lambda row: row["finding_id"])
    return _canonical_digest("b4-method-output-v2", {
        "execution": execution_digest(evidence), "run": run, "receipt": evidence.output_receipt,
        "claims": [asdict(c) for c in sorted(evidence.claims, key=lambda c: c.finding_id)],
    })


def measurement_digest(evidence: RunEvidence, usage_reconciled: bool) -> str:
    run = evidence.run
    return _canonical_digest("b4-method-measurement-v2", {
        "execution": execution_digest(evidence), "state": run.cost_state,
        "amount": run.cost_usd, "elapsed_ms": run.elapsed_ms, "receipt": run.measurement_receipt,
        "usage_reconciled": usage_reconciled,
    })


def _spec_errors(source: SourceBundle, spec: MethodOracle) -> list[str]:
    errors = _source_errors(source)
    if errors:
        return errors
    errors = _oracle_errors(source, spec.oracle)
    if errors:
        return errors
    facts = {f.key: f for c in spec.oracle.controls for f in c.facts}
    docs = {doc.document_id: doc for doc in source.documents}
    if (
        not isinstance(spec.facts, tuple)
        or any(not isinstance(f, FactEvidence) for f in spec.facts)
        or not _unique_tokens(tuple(f.fact_key for f in spec.facts))
        or {f.fact_key for f in spec.facts} != set(facts)
    ):
        return ["EXPECTED_FACT_SET_INVALID"]
    seen: set[str] = set()
    for fact in spec.facts:
        if not _token(fact.obligation) or not isinstance(fact.anchors, tuple) or not fact.anchors:
            errors.append("EXPECTED_OBLIGATION_OR_ANCHOR_MISSING")
            continue
        documents, requirements, locations = set(), set(), set()
        for anchor in fact.anchors:
            if (
                not isinstance(anchor, ExpectedAnchor)
                or not _token(anchor.anchor_id) or anchor.anchor_id in seen
                or not _token(anchor.clause_id) or not _unique_tokens(anchor.requirements)
                or not _verify_citation(Citation("PRIMARY", anchor.literal, anchor.parts), docs)
            ):
                errors.append("EXPECTED_ANCHOR_INVALID")
                continue
            seen.add(anchor.anchor_id)
            location = tuple(anchor.parts)
            if location in locations:
                errors.append("EXPECTED_ANCHOR_LOCATION_DUPLICATE")
            locations.add(location)
            documents.update(p.document_id for p in anchor.parts)
            requirements.update(anchor.requirements)
            if not all(_contains_literal(anchor.literal, value) for value in anchor.requirements):
                errors.append("EXPECTED_REQUIREMENT_WRONG_SOURCE")
        legacy = facts[fact.fact_key]
        if not set(legacy.required_documents) <= documents or not set(legacy.required_literals) <= requirements:
            errors.append("EXPECTED_FACT_REQUIREMENTS_INCOMPLETE")
    return sorted(set(errors))


def _run_errors(source: SourceBundle, spec: MethodOracle, e: RunEvidence) -> list[str]:
    r = e.run
    if (
        r.arm not in ARMS or r.case_id != source.case_id
        or r.source_sha256 != source_digest(source) or r.oracle_sha256 != oracle_digest(spec.oracle)
        or e.method_oracle_sha256 != method_oracle_digest(spec)
        or not _token(r.run_id) or type(r.run_sequence) is not int
        or r.run_sequence <= spec.oracle.frozen_sequence or r.terminal is not True
        or not _hash(e.config_sha256) or type(e.generation) is not int or e.generation < 0
        or not _token(e.producer_id) or not _token(e.output_receipt)
    ):
        return ["RUN_PROVENANCE_INVALID"]
    if (
        not isinstance(r.findings, tuple) or any(not isinstance(f, Finding) for f in r.findings)
        or not _unique_tokens(tuple(f.finding_id for f in r.findings))
        or not isinstance(e.claims, tuple) or any(not isinstance(c, ClaimRecord) for c in e.claims)
        or not _unique_tokens(tuple(c.finding_id for c in e.claims))
        or {c.finding_id for c in e.claims} != {f.finding_id for f in r.findings}
        or any(not _token(c.claim) for c in e.claims)
        or any(not isinstance(f.citations, tuple) for f in r.findings)
    ):
        return ["OUTPUT_CLAIM_IDENTITY_INVALID"]
    return []


def _measurement(e: RunEvidence) -> tuple[dict[str, Any], list[str]]:
    r, p = e.run, e.measurement
    value: dict[str, Any] = {
        "run_id": r.run_id, "cost_state": "UNKNOWN", "reconciled_cost_usd": None,
        "estimated_cost_usd": None, "elapsed_ms": None,
    }
    if (
        not isinstance(p, MeasurementReceipt) or not _token(p.receipt_id)
        or p.receipt_id != r.measurement_receipt or p.payload_sha256 != measurement_digest(e, p.usage_reconciled)
        or type(p.usage_reconciled) is not bool
    ):
        return value, ["MEASUREMENT_RECEIPT_UNBOUND"]
    errors = []
    if type(r.elapsed_ms) is int and r.elapsed_ms >= 0:
        value["elapsed_ms"] = r.elapsed_ms
    else:
        errors.append("LATENCY_NOT_VERIFIED")
    if r.cost_state == "UNKNOWN" and r.cost_usd is None and not p.usage_reconciled:
        return value, errors + ["COST_UNKNOWN"]
    amount = r.cost_usd
    if not isinstance(amount, str) or len(amount) > 64 or not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d+)?", amount):
        return value, errors + ["COST_AMOUNT_INVALID"]
    try:
        number = Decimal(amount)
    except InvalidOperation:
        return value, errors + ["COST_AMOUNT_INVALID"]
    if not number.is_finite() or number < 0:
        return value, errors + ["COST_AMOUNT_INVALID"]
    if r.cost_state == "RECONCILED" and p.usage_reconciled:
        value.update(cost_state="RECONCILED", reconciled_cost_usd=format(number, "f"))
    elif r.cost_state == "ESTIMATED" and not p.usage_reconciled:
        value.update(cost_state="ESTIMATED", estimated_cost_usd=format(number, "f"))
        errors.append("COST_ESTIMATED_NOT_RECONCILED")
    else:
        errors.append("COST_STATE_OR_USAGE_CONFLICT")
    return value, errors


def _matches(
    spec: MethodOracle, e: RunEvidence, producers: set[str],
) -> tuple[dict[str, MatchReceipt], list[str]]:
    receipts = e.adjudications
    findings = {f.finding_id: f for f in e.run.findings}
    claims = {c.finding_id: c for c in e.claims}
    facts = {f.key: c.control_id for c in spec.oracle.controls for f in c.facts}
    if (
        not isinstance(receipts, tuple) or any(not isinstance(r, MatchReceipt) for r in receipts)
        or not _unique_tokens(tuple(r.finding_id for r in receipts))
        or not _unique_tokens(tuple(r.receipt_id for r in receipts))
        or {r.finding_id for r in receipts} != set(findings)
    ):
        return {}, ["ADJUDICATION_SET_INCOMPLETE_OR_DUPLICATE"]
    valid, errors = {}, []
    for receipt in receipts:
        f = findings[receipt.finding_id]
        if (
            not _token(receipt.reviewer_id) or receipt.reviewer_id in producers
            or not _token(receipt.rationale) or receipt.receipt_id != f.adjudication_receipt
            or receipt.output_sha256 != output_digest(e) or receipt.oracle_sha256 != method_oracle_digest(spec)
            or receipt.finding_sha256 != finding_digest(f, claims[f.finding_id])
            or receipt.decision != f.adjudication or receipt.fact_key != f.fact_key
            or not isinstance(receipt.anchors, tuple) or len(receipt.anchors) != len(f.citations)
        ):
            errors.append("ADJUDICATION_RECEIPT_UNBOUND_OR_NOT_INDEPENDENT")
            continue
        if receipt.decision == "MATCH":
            if (
                not _token(receipt.fact_key) or receipt.fact_key not in facts
                or facts[receipt.fact_key] != _control_id(f.control_id)
            ):
                errors.append("ADJUDICATION_FACT_CONTROL_MISMATCH")
                continue
        elif receipt.decision in {"FALSE_POSITIVE", "AMBIGUOUS", "NO_EVALUABLE"}:
            if receipt.fact_key is not None or any(a is not None for a in receipt.anchors):
                errors.append("ADJUDICATION_NONMATCH_HAS_FACT")
                continue
        else:
            errors.append("ADJUDICATION_DECISION_INVALID")
            continue
        valid[f.finding_id] = receipt
    return valid, sorted(set(errors))


def _score(
    source: SourceBundle, spec: MethodOracle, e: RunEvidence, producers: set[str],
) -> tuple[dict[str, Any], dict[str, MatchReceipt], Fraction | None, Fraction | None]:
    run = e.run
    errors = _run_errors(source, spec, e)
    result: dict[str, Any] = {"blockers": errors, "failures": [], "measurement_blockers": []}
    if errors:
        return result, {}, None, None
    docs = {doc.document_id: doc for doc in source.documents}
    specs = {f.fact_key: {a.anchor_id: a for a in f.anchors} for f in spec.facts}
    matches, match_errors = _matches(spec, e, producers)
    coverage, coverage_errors = _coverage_metrics(run)
    cost, cost_errors = _measurement(e)
    errors.extend(match_errors + coverage_errors)
    semantic, qualified = set(), set()
    covered: dict[str, set[str]] = defaultdict(set)
    matched: Counter[str] = Counter()
    published = verified = missing_primary = invalid_structure = fp = unresolved = 0
    anchor_errors = published_invalid = 0
    review: Counter[str] = Counter()
    for finding in run.findings:
        if finding.review_status not in {"CONFIRMED", "REJECTED", "PENDING", "NOT_REVIEWED"}:
            errors.append("REVIEW_STATUS_INVALID")
        else:
            review[finding.review_status] += 1
        receipt = matches.get(finding.finding_id)
        anchors = specs[receipt.fact_key] if receipt is not None and receipt.decision == "MATCH" else {}
        if anchors:
            semantic.add(receipt.fact_key)
            matched[receipt.fact_key] += 1
        elif receipt is not None and receipt.decision == "FALSE_POSITIVE":
            fp += 1
        else:
            unresolved += 1
        primary_count = sum(isinstance(c, Citation) and c.role == "PRIMARY" for c in finding.citations)
        if primary_count != 1:
            invalid_structure += 1
        if primary_count == 0:
            missing_primary += 1
        good = set()
        valid_count = 0
        for index, cite in enumerate(finding.citations):
            published += 1
            original_valid = _verify_citation(cite, docs)
            if not original_valid:
                published_invalid += 1
            anchor_valid = receipt is not None
            if anchors:
                anchor_id = receipt.anchors[index]
                expected = anchors.get(anchor_id) if _token(anchor_id) else None
                anchor_valid = (
                    expected is not None and original_valid
                    and cite.text == expected.literal and cite.parts == expected.parts
                    and all(_contains_literal(cite.text, req) for req in expected.requirements)
                )
                if anchor_valid:
                    good.add(anchor_id)
                else:
                    anchor_errors += 1
            if original_valid and anchor_valid:
                verified += 1
                valid_count += 1
        if anchors:
            covered[receipt.fact_key].update(good)
            if primary_count == 1 and valid_count == len(finding.citations) and good == set(anchors):
                qualified.add(receipt.fact_key)
    missing_anchors = sum(len(set(specs[key]) - covered[key]) for key in semantic)
    # Distinct explicit requirements: original evidence anchors and the
    # primary-role slot of every published finding. Count missing slots
    # conservatively, even when both failures arise from one omission.
    missing_citation_slots = missing_primary + missing_anchors
    present = [c for c in spec.oracle.controls if c.state == "PRESENT"]
    critical = [c for c in present if c.critical]
    semantic_tp = sum(all(f.key in semantic for f in c.facts) for c in critical)
    qualified_tp = sum(all(f.key in qualified for f in c.facts) for c in critical)
    tp = sum(all(f.key in qualified for f in c.facts) for c in present)
    sem_ratio = Fraction(semantic_tp, len(critical))
    qual_ratio = Fraction(qualified_tp, len(critical))
    if unresolved:
        errors.append("ADJUDICATIONS_UNRESOLVED")
    failures = []
    if published != verified or invalid_structure or missing_anchors:
        failures.append("CITATION_RIGOR_FAILED")
    if coverage is not None and coverage["silent_missing"]:
        failures.append("SILENT_WINDOW_LOSS")
    result.update({
        "blockers": sorted(set(errors)), "failures": failures, "measurement_blockers": cost_errors,
        "critical_expected": len(critical), "critical_semantic_tp": semantic_tp,
        "critical_semantic_fn": len(critical) - semantic_tp,
        "critical_qualified_tp": qualified_tp, "critical_qualified_fn": len(critical) - qualified_tp,
        "semantic_critical_percent": _percent(sem_ratio), "qualified_critical_percent": _percent(qual_ratio),
        "control_tp": tp, "control_fn": len(present) - tp,
        "false_positives": fp, "unresolved": unresolved,
        "fp_among_adjudicated_percent": _percent(_ratio(fp, fp + sum(matched.values()))),
        "duplicates": sum(n - 1 for n in matched.values()),
        "review_rejected": review["REJECTED"], "review_confirmed": review["CONFIRMED"],
        "review_pending": review["PENDING"] + review["NOT_REVIEWED"],
        "review_rejected_percent": _percent(_ratio(review["REJECTED"], review["REJECTED"] + review["CONFIRMED"])),
        "citations_published": published, "citations_verified": verified,
        "citations_invalid_original": published_invalid, "citations_wrong_expected_anchor": anchor_errors,
        "missing_primary": missing_primary, "missing_expected_anchors": missing_anchors,
        "citation_denominator": published + missing_citation_slots,
        "citation_percent": _percent(_ratio(verified, published + missing_citation_slots)),
        "coverage": coverage, "measurement": cost,
    })
    return result, matches, sem_ratio, qual_ratio


def _lineage_errors(
    raw: RunEvidence, final: RunEvidence, receipt: ConsolidationReceipt | None,
    raw_matches: dict[str, MatchReceipt], final_matches: dict[str, MatchReceipt],
) -> list[str]:
    if execution_digest(raw) != execution_digest(final) or raw.run.coverage != final.run.coverage:
        return ["PIPELINE_EXECUTION_OR_LEDGER_MISMATCH"]
    if (
        not isinstance(receipt, ConsolidationReceipt) or not _token(receipt.receipt_id)
        or receipt.raw_output_sha256 != output_digest(raw) or receipt.final_output_sha256 != output_digest(final)
        or not isinstance(receipt.members, tuple) or not isinstance(receipt.occurrences, tuple)
        or any(not isinstance(m, MemberLink) for m in receipt.members)
        or any(not isinstance(o, OccurrenceLink) for o in receipt.occurrences)
    ):
        return ["CONSOLIDATION_RECEIPT_UNBOUND"]
    rfind = {f.finding_id: f for f in raw.run.findings}
    ffind = {f.finding_id: f for f in final.run.findings}
    members = {m.raw_finding_id: m.final_finding_id for m in receipt.members}
    if (
        len(members) != len(receipt.members) or set(members) != set(rfind)
        or set(members.values()) != set(ffind)
    ):
        return ["CONSOLIDATION_MEMBERS_LOST_OR_ADDED"]
    errors = []
    raw_claims = {c.finding_id: c.claim for c in raw.claims}
    final_claims = {c.finding_id: c.claim for c in final.claims}
    for raw_id, final_id in members.items():
        left, right = raw_matches.get(raw_id), final_matches.get(final_id)
        if (
            left is None or right is None or left.decision != right.decision
            or left.fact_key != right.fact_key
            or _control_id(rfind[raw_id].control_id) != _control_id(ffind[final_id].control_id)
        ):
            errors.append("CONSOLIDATION_MEMBER_ADJUDICATION_CHANGED")
        elif left.decision != "MATCH" and raw_claims[raw_id] != final_claims[final_id]:
            errors.append("CONSOLIDATION_UNMATCHED_CLAIM_CHANGED")
    raw_refs = {(key, i) for key, f in rfind.items() for i in range(len(f.citations))}
    final_refs = {(key, i) for key, f in ffind.items() for i in range(len(f.citations))}
    seen_raw, seen_final = set(), set()
    for link in receipt.occurrences:
        a, b = (link.raw_finding_id, link.raw_index), (link.final_finding_id, link.final_index)
        if (
            type(link.raw_index) is not int or type(link.final_index) is not int
            or a not in raw_refs or b not in final_refs or a in seen_raw
            or members.get(link.raw_finding_id) != link.final_finding_id
        ):
            errors.append("CONSOLIDATION_OCCURRENCE_LINK_INVALID")
            continue
        seen_raw.add(a)
        seen_final.add(b)
        rc, fc = rfind[a[0]].citations[a[1]], ffind[b[0]].citations[b[1]]
        left, right = raw_matches.get(a[0]), final_matches.get(b[0])
        if not isinstance(rc, Citation) or not isinstance(fc, Citation) or (
            rc.text != fc.text or rc.parts != fc.parts
            or (rc.role != fc.role and (rc.role, fc.role) != ("PRIMARY", "SUPPORTING"))
            or left is None or right is None or left.anchors[a[1]] != right.anchors[b[1]]
        ):
            errors.append("CONSOLIDATION_OCCURRENCE_ALTERED_OR_PROMOTED")
    if seen_raw != raw_refs or seen_final != final_refs:
        errors.append("CONSOLIDATION_OCCURRENCES_LOST_OR_ADDED")
    return sorted(set(errors))


def evaluate_method_case(
    source: SourceBundle, spec: MethodOracle, arms: tuple[RunEvidence, ...],
    lineage: ConsolidationReceipt | None,
) -> dict[str, Any]:
    """Evaluate a synthetic normalized case, not an authorized contract.

    Raw recall may be below threshold while legitimate union qualifies a
    consolidated fact. Raw integrity/citation/coverage failures may not be
    compensated. The two direct families' qualified and semantic maxima are
    both visible; cost and latency are counted per unique execution.
    """
    out: dict[str, Any] = {
        "schema": "b4-d4-method-synthetic-v2", "scope": "SYNTHETIC_COMPONENT_ONLY",
        "acceptance_authorized": False, "verdict": "NOT_EVALUABLE", "quality_verdict": "NOT_EVALUABLE",
        "arms": {}, "comparisons": {}, "blockers": [], "known_failures": [],
        "measurement_blockers": [], "unique_executions": {},
        "reconciled_total_usd": None, "best_direct_qualified_percent": None,
        "best_direct_semantic_percent": None,
    }
    errors = _spec_errors(source, spec)
    if errors:
        out["blockers"] = errors
        return out
    if (
        not isinstance(arms, tuple) or any(not isinstance(a, RunEvidence) for a in arms)
        or any(a.run.arm not in ARMS for a in arms)
        or not _unique_tokens(tuple(a.run.arm for a in arms))
    ):
        out["blockers"] = ["ARM_IDENTITY_INVALID"]
        return out
    by_arm = {a.run.arm: a for a in arms}
    if set(by_arm) != set(ARMS):
        errors.append("COMPARISON_ARMS_MISSING")
    producers = {a.producer_id for a in arms if _token(a.producer_id)}
    receipt_ids = [
        r.receipt_id for a in arms if isinstance(a.adjudications, tuple)
        for r in a.adjudications if isinstance(r, MatchReceipt)
    ]
    if not _unique_tokens(tuple(receipt_ids)):
        errors.append("ADJUDICATION_RECEIPT_REPLAY")
    matches, sem, qual = {}, {}, {}
    for arm in ARMS:
        if arm not in by_arm:
            continue
        result, matches[arm], sem[arm], qual[arm] = _score(source, spec, by_arm[arm], producers)
        out["arms"][arm] = result
    if all(a in by_arm for a in ARMS[:2]) and all(qual.get(a) is not None for a in ARMS[:2]):
        errors.extend(_lineage_errors(
            by_arm["windows"], by_arm["consolidated"], lineage, matches["windows"], matches["consolidated"],
        ))
    else:
        errors.append("PIPELINE_OCCURRENCES_NOT_RECONCILED")
    if set(by_arm) == set(ARMS):
        execution_ids = tuple(by_arm[a].run.run_id for a in ("windows", *DIRECT_ARMS))
        if not _unique_tokens(execution_ids):
            errors.append("DIRECT_EXECUTION_NOT_INDEPENDENT")
    direct_ready = all(
        qual.get(a) is not None and not out["arms"][a]["blockers"] for a in DIRECT_ARMS
    )
    best_qual = max(qual[a] for a in DIRECT_ARMS) if direct_ready else None
    best_sem = max(sem[a] for a in DIRECT_ARMS) if direct_ready else None
    out["best_direct_qualified_percent"] = _percent(best_qual)
    out["best_direct_semantic_percent"] = _percent(best_sem)
    if not direct_ready:
        errors.append("DIRECT_BASELINE_NOT_EVALUABLE")
    for arm, result in out["arms"].items():
        errors.extend(f"{arm}:{e}" for e in result["blockers"])
        out["known_failures"].extend(f"{arm}:{f}" for f in result["failures"])
        out["measurement_blockers"].extend(f"{arm}:{e}" for e in result["measurement_blockers"])
    for arm in ARMS[:2]:
        q, s = qual.get(arm), sem.get(arm)
        failures = list(out["arms"].get(arm, {}).get("failures", []))
        if q is not None and q < CRITICAL_THRESHOLD:
            failures.append("BELOW_CRITICAL_THRESHOLD")
        if q is not None and best_qual is not None and q < best_qual:
            failures.append("BELOW_BEST_DIRECT")
        out["known_failures"].extend(f"{arm}:{f}" for f in failures)
        out["comparisons"][arm] = {
            "verdict": "NOT_EVALUABLE" if errors or q is None or best_qual is None else "FAIL" if failures else "PASS",
            "failures": sorted(set(failures)),
            "delta_qualified_pp": _percent(q - best_qual) if q is not None and best_qual is not None else None,
            "delta_semantic_pp": _percent(s - best_sem) if s is not None and best_sem is not None else None,
            "semantic_below_best": s < best_sem if s is not None and best_sem is not None else None,
        }
    # Known raw integrity failures never become merely a recall shortfall.
    raw_integrity = bool(out["arms"].get("windows", {}).get("failures"))
    if raw_integrity:
        out["known_failures"].append("consolidated:RAW_INTEGRITY_FAILURE")
        out["comparisons"]["consolidated"]["failures"].append("RAW_INTEGRITY_FAILURE")
        if out["comparisons"]["consolidated"]["verdict"] == "PASS":
            out["comparisons"]["consolidated"]["verdict"] = "FAIL"
    if all(a in by_arm and "measurement" in out["arms"].get(a, {}) for a in ARMS[:2]):
        r, f = by_arm["windows"], by_arm["consolidated"]
        if r.measurement != f.measurement or out["arms"]["windows"]["measurement"] != out["arms"]["consolidated"]["measurement"]:
            out["measurement_blockers"].append("PIPELINE_MEASUREMENT_DIVERGENCE")
    for arm in ("windows", *DIRECT_ARMS):
        result = out["arms"].get(arm, {})
        if "measurement" in result:
            run_id = by_arm[arm].run.run_id
            if run_id not in out["unique_executions"]:
                out["unique_executions"][run_id] = result["measurement"]
            else:
                out["measurement_blockers"].append("EXECUTION_MEASUREMENT_IDENTITY_DUPLICATE")
    measurement_ids = tuple(
        by_arm[a].measurement.receipt_id for a in ("windows", *DIRECT_ARMS)
        if a in by_arm and isinstance(by_arm[a].measurement, MeasurementReceipt)
    )
    if not _unique_tokens(measurement_ids):
        out["measurement_blockers"].append("MEASUREMENT_RECEIPT_REPLAY")
    if (
        len(out["unique_executions"]) == 3 and not out["measurement_blockers"]
        and all(m["reconciled_cost_usd"] is not None for m in out["unique_executions"].values())
    ):
        with localcontext() as context:
            context.prec = 128
            out["reconciled_total_usd"] = format(sum(
                (Decimal(m["reconciled_cost_usd"]) for m in out["unique_executions"].values()), Decimal(0),
            ), "f")
    out["blockers"] = sorted(set(errors))
    out["measurement_blockers"] = sorted(set(out["measurement_blockers"]))
    out["known_failures"] = sorted(set(out["known_failures"]))
    out["quality_verdict"] = out["comparisons"]["consolidated"]["verdict"]
    if not out["measurement_blockers"]:
        out["verdict"] = out["quality_verdict"]
    return out
