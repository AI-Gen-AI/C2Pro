"""B4: deterministic per-case D4 scoring core (synthetic component only).

No file/DB/network/provider access, no financial reducer, no authorization.
Inputs are normalized, independently adjudicated receipts. A digest binds
bytes, not authority; page evidence must come from the physical-source owner.
The live B0/B3/N4/HITL adapters and authenticity checks remain outside this
candidate and HOLD. Never treat synthetic PASS as contract acceptance.

Critical detection requires all independently matched oracle facts of a
present critical control, with exact evidence and required figure literals.
Raw semantic recall is also reported. Absent controls are explicit; pending
controls block the denominator. Duplicates never add credit. False positives
and review rejections are separate. Declared gaps are visible but preclude
complete evaluation. No new quality threshold for noise or cost is implied.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from hashlib import sha256
from typing import Any

CRITICAL_IDS = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 20})
CONTROL_IDS = frozenset(range(1, 21))
ARMS = ("windows", "consolidated", "direct_anthropic", "direct_openai")
PIPELINE_ARMS = frozenset(ARMS[:2])
DIRECT_ARMS = ARMS[2:]
CRITICAL_THRESHOLD = Fraction(9, 10)
_HEX = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Page:
    number: int
    text: str | None
    original_verified: bool


@dataclass(frozen=True)
class ProjectionSpan:
    """Producer-supplied range in exact N2 text, never a reconstructed map."""

    page: int
    start: int
    end: int


@dataclass(frozen=True)
class SourceDocument:
    document_id: str
    revision_id: str
    blob_sha256: str
    parsed_sha256: str
    n2_sha256: str
    physical_page_count: int
    pages: tuple[Page, ...]
    authority_receipt: str
    projection_text: str
    projection_spans: tuple[ProjectionSpan, ...]
    projection_receipt: str


@dataclass(frozen=True)
class SourceBundle:
    case_id: str
    documents: tuple[SourceDocument, ...]
    scope: str = "SYNTHETIC"


@dataclass(frozen=True)
class QuotePart:
    document_id: str
    revision_id: str
    page: int
    start: int
    end: int


@dataclass(frozen=True)
class Citation:
    role: str
    text: str
    parts: tuple[QuotePart, ...]


@dataclass(frozen=True)
class Fact:
    key: str
    required_documents: tuple[str, ...]
    required_literals: tuple[str, ...] = ()


@dataclass(frozen=True)
class Control:
    control_id: int
    critical: bool
    state: str
    facts: tuple[Fact, ...] = ()


@dataclass(frozen=True)
class Oracle:
    case_id: str
    source_sha256: str
    approval_receipt: str | None
    frozen_sequence: int
    controls: tuple[Control, ...]


@dataclass(frozen=True)
class Finding:
    finding_id: str
    control_id: int | str | None
    adjudication: str
    adjudication_receipt: str | None
    fact_key: str | None
    citations: tuple[Citation, ...]
    review_status: str = "NOT_REVIEWED"


@dataclass(frozen=True)
class WindowCoverage:
    receipt_id: str
    expected: tuple[str, ...]
    examined: tuple[str, ...]
    declared_gaps: tuple[str, ...]


@dataclass(frozen=True)
class Run:
    arm: str
    run_id: str
    case_id: str
    source_sha256: str
    oracle_sha256: str
    run_sequence: int
    terminal: bool
    findings: tuple[Finding, ...]
    coverage: WindowCoverage | None
    cost_state: str
    cost_usd: str | None
    elapsed_ms: int | None
    measurement_receipt: str | None


def _canonical_digest(domain: str, value: Any) -> str:
    encoded = json.dumps(
        {"domain": domain, "value": value}, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def source_digest(source: SourceBundle) -> str:
    """Digest of exact normalized source evidence, not a trust certificate."""
    return _canonical_digest("b4-source-v1", asdict(source))


def oracle_digest(oracle: Oracle) -> str:
    """Binds exact approved rows and their source/freeze identity."""
    return _canonical_digest("b4-oracle-v1", asdict(oracle))


def _token(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _hash(value: object) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _unique_tokens(values: object) -> bool:
    return (
        isinstance(values, tuple)
        and all(_token(value) for value in values)
        and len(set(values)) == len(values)
    )


def _control_id(value: object) -> int | None:
    if type(value) is int and value in CONTROL_IDS:
        return value
    if isinstance(value, str) and re.fullmatch(r"EPC-\d{2}", value):
        number = int(value[4:])
        return number if number in CONTROL_IDS else None
    return None


def _percent(value: Fraction | None) -> str | None:
    if value is None:
        return None
    return format(Decimal(value.numerator * 100) / Decimal(value.denominator), ".2f")


def _ratio(numerator: int, denominator: int) -> Fraction | None:
    return Fraction(numerator, denominator) if denominator else None


def _projection_valid(doc: SourceDocument) -> bool:
    """Check shape and byte digest of the supplied map; do not remap N2.

    Authenticity and original-to-projection correspondence are upstream
    responsibilities. An empty physical page is not an invented span.
    """
    if (
        not _token(doc.projection_receipt)
        or not isinstance(doc.projection_text, str) or not doc.projection_text
        or sha256(doc.projection_text.encode("utf-8")).hexdigest() != doc.n2_sha256
        or not isinstance(doc.projection_spans, tuple) or not doc.projection_spans
    ):
        return False
    cursor = last_page = 0
    for span in doc.projection_spans:
        if (
            not isinstance(span, ProjectionSpan)
            or type(span.page) is not int or not last_page < span.page <= doc.physical_page_count
            or type(span.start) is not int or type(span.end) is not int
            or span.start != cursor or not span.start < span.end <= len(doc.projection_text)
        ):
            return False
        page = doc.pages[span.page - 1]
        if page.original_verified and page.text == "":
            return False
        cursor, last_page = span.end, span.page
    return cursor == len(doc.projection_text)


def _source_errors(source: SourceBundle) -> list[str]:
    if source.scope != "SYNTHETIC":
        return ["REAL_SOURCE_NOT_AUTHORIZED"]
    if not _token(source.case_id) or not isinstance(source.documents, tuple) or not source.documents:
        return ["SOURCE_IDENTITY_MISSING"]
    if any(not isinstance(doc, SourceDocument) for doc in source.documents):
        return ["SOURCE_DOCUMENT_INVALID"]
    ids = tuple(doc.document_id for doc in source.documents)
    if not _unique_tokens(ids):
        return ["SOURCE_DOCUMENT_IDENTITY_INVALID"]
    errors = []
    for doc in source.documents:
        if not (
            _token(doc.revision_id) and _token(doc.authority_receipt)
            and all(_hash(value) for value in (doc.blob_sha256, doc.parsed_sha256, doc.n2_sha256))
            and type(doc.physical_page_count) is int and doc.physical_page_count > 0
            and isinstance(doc.pages, tuple)
            and all(isinstance(page, Page) for page in doc.pages)
        ):
            errors.append("SOURCE_PROVENANCE_INVALID")
            continue
        if (
            len(doc.pages) != doc.physical_page_count
            or any(type(page.number) is not int for page in doc.pages)
            or tuple(page.number for page in doc.pages) != tuple(range(1, doc.physical_page_count + 1))
        ):
            errors.append("PHYSICAL_PAGE_INVENTORY_INVALID")
        elif not _projection_valid(doc):
            errors.append("N2_PROJECTION_COVERAGE_INVALID")
        if any(
            type(page.original_verified) is not bool
            or (page.text is not None and not isinstance(page.text, str))
            or (page.original_verified and page.text is None)
            for page in doc.pages
        ):
            errors.append("PHYSICAL_PAGE_EVIDENCE_INVALID")
    return sorted(set(errors))


def _oracle_errors(source: SourceBundle, oracle: Oracle) -> list[str]:
    errors = []
    if (
        oracle.case_id != source.case_id or oracle.source_sha256 != source_digest(source)
        or not _token(oracle.approval_receipt)
        or type(oracle.frozen_sequence) is not int or oracle.frozen_sequence < 0
    ):
        errors.append("ORACLE_UNAPPROVED_OR_WRONG_SOURCE")
    if not isinstance(oracle.controls, tuple) or any(
        not isinstance(control, Control) or type(control.control_id) is not int
        for control in oracle.controls
    ):
        return errors + ["ORACLE_TAXONOMY_INVALID"]
    ids = tuple(control.control_id for control in oracle.controls)
    if len(ids) != len(CONTROL_IDS) or set(ids) != CONTROL_IDS:
        errors.append("ORACLE_TAXONOMY_INVALID")
    facts_seen: set[str] = set()
    doc_ids = {doc.document_id for doc in source.documents}
    for control in oracle.controls:
        if type(control.critical) is not bool or control.critical != (control.control_id in CRITICAL_IDS):
            errors.append("ORACLE_CRITICAL_FLAG_INVALID")
        if control.state not in {"PRESENT", "ABSENT"}:
            errors.append("ORACLE_CONTROL_UNADJUDICATED")
        if not isinstance(control.facts, tuple) or (
            control.state == "PRESENT" and not control.facts
        ) or (control.state == "ABSENT" and control.facts):
            errors.append("ORACLE_FACTS_INVALID")
            continue
        for fact in control.facts:
            if not isinstance(fact, Fact) or not _token(fact.key) or fact.key in facts_seen:
                errors.append("ORACLE_FACT_IDENTITY_INVALID")
                continue
            facts_seen.add(fact.key)
            if (
                not _unique_tokens(fact.required_documents) or not fact.required_documents
                or not set(fact.required_documents) <= doc_ids
                or not _unique_tokens(fact.required_literals)
            ):
                errors.append("ORACLE_FACT_REQUIREMENTS_INVALID")
    if not any(control.critical and control.state == "PRESENT" for control in oracle.controls):
        errors.append("NO_POSITIVE_CRITICAL_DENOMINATOR")
    return sorted(set(errors))


def _verify_citation(citation: Citation, documents: dict[str, SourceDocument]) -> bool:
    """Exact original text at the supplied occurrence, never first-match search.

    Cross-page quotes must join exact original slices without inserting new
    separators. Intermediate slices must cover their entire physical page.
    Unavailable/observed-only pages never confer original literal evidence.
    """
    if (
        not isinstance(citation, Citation)
        or citation.role not in {"PRIMARY", "SUPPORTING"}
        or not isinstance(citation.text, str) or not citation.text.strip()
        or not isinstance(citation.parts, tuple) or not citation.parts
        or any(not isinstance(part, QuotePart) for part in citation.parts)
    ):
        return False
    first = citation.parts[0]
    if not _token(first.document_id):
        return False
    doc = documents.get(first.document_id)
    if doc is None:
        return False
    fragments = []
    prior: QuotePart | None = None
    for part in citation.parts:
        if (
            part.document_id != doc.document_id or part.revision_id != doc.revision_id
            or type(part.page) is not int or not 1 <= part.page <= doc.physical_page_count
            or type(part.start) is not int or type(part.end) is not int
        ):
            return False
        page = doc.pages[part.page - 1]
        if (
            not page.original_verified or page.text is None
            or not 0 <= part.start < part.end <= len(page.text)
        ):
            return False
        if prior is not None and (
            part.page != prior.page + 1 or part.start != 0
            or prior.end != len(doc.pages[prior.page - 1].text or "")
        ):
            return False
        fragments.append(page.text[part.start:part.end])
        prior = part
    return "".join(fragments) == citation.text


def _contains_literal(text: str, literal: str) -> bool:
    # Avoid credit for a substring of another numeric token (10% in 110%,
    # or 1 in 1.5). No normalization, currency conversion or fuzzy matching.
    return re.search(
        r"(?<!\w)(?<!\d[.,])" + re.escape(literal) + r"(?!\w)(?![.,]\d)", text,
    ) is not None


def _coverage_metrics(
    run: Run,
) -> tuple[dict[str, Any] | None, list[str]]:
    cov = run.coverage
    if run.arm in DIRECT_ARMS:
        return None, [] if cov is None else ["DIRECT_HAS_WINDOW_RECEIPT"]
    if (
        not isinstance(cov, WindowCoverage) or not _token(cov.receipt_id)
        or not _unique_tokens(cov.expected) or not cov.expected
        or not _unique_tokens(cov.examined) or not _unique_tokens(cov.declared_gaps)
    ):
        return None, ["WINDOW_LEDGER_RECEIPT_INVALID"]
    expected, examined, gaps = set(cov.expected), set(cov.examined), set(cov.declared_gaps)
    if not (examined | gaps) <= expected or examined & gaps:
        return None, ["WINDOW_LEDGER_CONFLICT"]
    silent = expected - examined - gaps
    metrics = {
        "expected": len(expected), "examined": len(examined),
        "examined_percent": _percent(_ratio(len(examined), len(expected))),
        "declared_gaps": len(gaps), "silent_missing": len(silent),
        "declared_gap_ids": sorted(gaps), "silent_missing_ids": sorted(silent),
    }
    return metrics, ["DECLARED_GAPS_REMAIN"] if gaps else []


def _measurement(run: Run) -> tuple[str | None, int | None, list[str]]:
    cost = None
    elapsed = None
    errors = []
    if _token(run.measurement_receipt):
        if (
            run.cost_state == "RECONCILED"
            and isinstance(run.cost_usd, str)
            and len(run.cost_usd) <= 64
            and re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d+)?", run.cost_usd)
        ):
            try:
                amount = Decimal(run.cost_usd)
                if amount.is_finite() and amount >= 0:
                    cost = format(amount, "f")
            except InvalidOperation:
                pass
        if type(run.elapsed_ms) is int and run.elapsed_ms >= 0:
            elapsed = run.elapsed_ms
    if cost is None:
        errors.append("COST_NOT_RECONCILED")
    if elapsed is None:
        errors.append("LATENCY_NOT_VERIFIED")
    return cost, elapsed, errors


def _score_run(
    source: SourceBundle, oracle: Oracle, run: Run,
) -> tuple[dict[str, Any] | None, Fraction | None, list[str]]:
    if (
        run.case_id != source.case_id or run.source_sha256 != source_digest(source)
        or run.oracle_sha256 != oracle_digest(oracle) or not _token(run.run_id)
        or type(run.run_sequence) is not int or run.run_sequence <= oracle.frozen_sequence
    ):
        return None, None, ["RUN_IDENTITY_OR_FREEZE_INVALID"]
    if (
        not isinstance(run.findings, tuple)
        or any(not isinstance(finding, Finding) for finding in run.findings)
        or not _unique_tokens(tuple(finding.finding_id for finding in run.findings))
    ):
        return None, None, ["FINDING_IDENTITY_INVALID"]
    docs = {doc.document_id: doc for doc in source.documents}
    facts = {
        fact.key: (control.control_id, fact)
        for control in oracle.controls for fact in control.facts
    }
    semantic: set[str] = set()
    qualified: set[str] = set()
    matches: Counter[str] = Counter()
    valid_citations = invalid_citations = structure_errors = 0
    required_figures = missing_figures = missing_sources = 0
    false_positives = unresolved = 0
    review_confirmed = review_rejected = review_pending = 0
    errors = []
    if run.terminal is not True:
        errors.append("RUN_NOT_TERMINAL")
    coverage, coverage_errors = _coverage_metrics(run)
    cost, elapsed, measurement_errors = _measurement(run)
    errors.extend(coverage_errors + measurement_errors)
    for finding in run.findings:
        if finding.review_status == "CONFIRMED":
            review_confirmed += 1
        elif finding.review_status == "REJECTED":
            review_rejected += 1
        elif finding.review_status in {"PENDING", "NOT_REVIEWED"}:
            review_pending += 1
        else:
            errors.append("REVIEW_STATUS_INVALID")

        if not isinstance(finding.citations, tuple):
            errors.append("CITATION_COLLECTION_INVALID")
            citations = ()
        else:
            citations = finding.citations
        valid = tuple(citation for citation in citations if _verify_citation(citation, docs))
        valid_citations += len(valid)
        invalid_citations += len(citations) - len(valid)
        primary_count = sum(
            isinstance(citation, Citation) and citation.role == "PRIMARY" for citation in citations
        )
        structurally_valid = primary_count == 1
        if not structurally_valid:
            structure_errors += 1

        if (
            finding.adjudication == "FALSE_POSITIVE" and finding.fact_key is None
            and _token(finding.adjudication_receipt)
        ):
            false_positives += 1
            continue
        fact_entry = facts.get(finding.fact_key) if _token(finding.fact_key) else None
        if (
            finding.adjudication != "MATCH" or not _token(finding.adjudication_receipt)
            or fact_entry is None or _control_id(finding.control_id) != fact_entry[0]
        ):
            unresolved += 1
            continue
        _, fact = fact_entry
        semantic.add(fact.key)
        matches[fact.key] += 1
        cited_docs = {part.document_id for citation in valid for part in citation.parts}
        sources_missing = len(set(fact.required_documents) - cited_docs)
        literals_missing = sum(
            not any(_contains_literal(citation.text, literal) for citation in valid)
            for literal in fact.required_literals
        )
        missing_sources += sources_missing
        required_figures += len(fact.required_literals)
        missing_figures += literals_missing
        if structurally_valid and len(valid) == len(citations) and not sources_missing and not literals_missing:
            qualified.add(fact.key)

    present = tuple(control for control in oracle.controls if control.state == "PRESENT")
    critical = tuple(control for control in present if control.critical)
    semantic_critical = sum(all(fact.key in semantic for fact in control.facts) for control in critical)
    detected = sum(all(fact.key in qualified for fact in control.facts) for control in critical)
    detected_all = sum(all(fact.key in qualified for fact in control.facts) for control in present)
    critical_ratio = Fraction(detected, len(critical))
    citation_total = valid_citations + invalid_citations
    if unresolved:
        errors.append("ADJUDICATIONS_UNRESOLVED")
    metrics = {
        "run_id": run.run_id,
        "critical_expected": len(critical), "critical_detected": detected,
        "critical_percent": _percent(critical_ratio),
        "semantic_critical_detected": semantic_critical,
        "semantic_critical_percent": _percent(_ratio(semantic_critical, len(critical))),
        "present_controls": len(present), "detected_controls": detected_all,
        "absent_controls": len(oracle.controls) - len(present),
        "physical_pages": sum(doc.physical_page_count for doc in docs.values()),
        "pages_with_text": sum(bool(page.text) for doc in docs.values() for page in doc.pages),
        "n2_pages_represented": sum(len(doc.projection_spans) for doc in docs.values()),
        "n2_projected_characters": sum(len(doc.projection_text) for doc in docs.values()),
        "n2_projection_shape_percent": "100.00",
        "findings": len(run.findings),
        "citation_valid": valid_citations, "citation_invalid": invalid_citations,
        "citation_total": citation_total, "citation_structure_errors": structure_errors,
        "citation_percent": _percent(_ratio(valid_citations, citation_total)),
        "figure_requirements": required_figures, "missing_figure_requirements": missing_figures,
        "figure_percent": _percent(_ratio(required_figures - missing_figures, required_figures)),
        "missing_source_requirements": missing_sources,
        "matched_findings": sum(matches.values()),
        "unique_matched_facts": len(matches),
        "duplicate_findings": sum(count - 1 for count in matches.values()),
        "false_positives": false_positives,
        "false_positive_percent": _percent(_ratio(false_positives, sum(matches.values()) + false_positives)),
        "unresolved_adjudications": unresolved,
        "review_confirmed": review_confirmed, "review_rejected": review_rejected,
        "review_pending": review_pending,
        "review_rejected_percent": _percent(_ratio(review_rejected, review_confirmed + review_rejected)),
        "coverage": coverage, "cost_usd": cost, "elapsed_ms": elapsed,
    }
    return metrics, critical_ratio, sorted(set(errors))


def evaluate_case(source: SourceBundle, oracle: Oracle, runs: tuple[Run, ...]) -> dict[str, Any]:
    """Compare one synthetic contract, never average across contracts.

    Both direct families are mandatory; windows and consolidated views must
    share the original run and window ledger. Costs are separate observations,
    not additive for two views of one extraction. No live export/admission.
    """
    result: dict[str, Any] = {
        "schema": "b4-d4-synthetic-v1", "scope": "SYNTHETIC_COMPONENT_ONLY",
        "case_id": source.case_id, "acceptance_authorized": False,
        "verdict": "NOT_EVALUABLE", "blockers": [],
        "arms": {}, "comparisons": {}, "best_direct_critical_percent": None,
    }
    blockers = _source_errors(source)
    if not blockers:
        blockers = _oracle_errors(source, oracle)
    if blockers:
        result["blockers"] = sorted(set(blockers))
        return result
    if (
        not isinstance(runs, tuple) or any(not isinstance(run, Run) for run in runs)
        or any(run.arm not in ARMS for run in runs)
        or len({run.arm for run in runs}) != len(runs)
    ):
        result["blockers"] = ["ARM_IDENTITY_INVALID"]
        return result
    by_arm = {run.arm: run for run in runs}
    global_blockers = []
    if set(by_arm) != set(ARMS):
        global_blockers.append("COMPARISON_ARMS_MISSING")
    if all(arm in by_arm for arm in ARMS[:2]):
        windows, consolidated = (by_arm[arm] for arm in ARMS[:2])
        if windows.run_id != consolidated.run_id or windows.coverage != consolidated.coverage:
            global_blockers.append("PIPELINE_RUN_OR_LEDGER_MISMATCH")
    if all(arm in by_arm for arm in ARMS):
        ids = (by_arm["windows"].run_id, *(by_arm[arm].run_id for arm in DIRECT_ARMS))
        if not _unique_tokens(ids):
            global_blockers.append("DIRECT_RUNS_NOT_INDEPENDENT")

    fractions = {}
    arm_errors = {}
    for arm in ARMS:
        if arm not in by_arm:
            continue
        metrics, critical, errors = _score_run(source, oracle, by_arm[arm])
        if metrics is not None:
            result["arms"][arm] = metrics
        if critical is not None:
            fractions[arm] = critical
        arm_errors[arm] = errors
    direct_ready = all(arm in fractions and not arm_errors.get(arm) for arm in DIRECT_ARMS)
    best = max(fractions[arm] for arm in DIRECT_ARMS) if direct_ready else None
    result["best_direct_critical_percent"] = _percent(best)
    if best is None:
        global_blockers.append("DIRECT_BASELINE_NOT_EVALUABLE")
    all_blockers = sorted(set(global_blockers + [
        f"{arm}:{error}" for arm, errors in arm_errors.items() for error in errors
    ]))
    result["blockers"] = all_blockers
    for arm in ARMS[:2]:
        current = fractions.get(arm)
        metrics = result["arms"].get(arm)
        failures = []
        if current is not None and current < CRITICAL_THRESHOLD:
            failures.append("BELOW_CRITICAL_THRESHOLD")
        if current is not None and best is not None and current < best:
            failures.append("BELOW_BEST_DIRECT")
        if metrics is not None:
            if metrics["citation_invalid"] or metrics["citation_structure_errors"]:
                failures.append("CITATION_RIGOR_FAILED")
            coverage = metrics["coverage"]
            if coverage is not None and coverage["silent_missing"]:
                failures.append("SILENT_WINDOW_LOSS")
        relevant_blockers = sorted(set(global_blockers + arm_errors.get(arm, [])))
        verdict = (
            "NOT_EVALUABLE" if relevant_blockers or current is None or best is None
            else "FAIL" if failures else "PASS"
        )
        result["comparisons"][arm] = {
            "verdict": verdict, "failures": sorted(failures), "blockers": relevant_blockers,
            "delta_critical_pp": _percent(current - best) if current is not None and best is not None else None,
        }
    result["verdict"] = result["comparisons"]["consolidated"]["verdict"]
    # A missing/unusable raw-window view invalidates the complete comparison.
    if arm_errors.get("windows") or "windows" not in fractions:
        result["verdict"] = "NOT_EVALUABLE"
    return result
