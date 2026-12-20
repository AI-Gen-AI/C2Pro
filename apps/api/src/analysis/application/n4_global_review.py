"""WP3: opt-in whole-document N4 review on the existing spend ledger.

No graph/runtime activation, fallback providers or canonical approval here.
Physical pages must be bound to the exact N2 projection before generation.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel

from src.analysis.adapters.persistence.n4_incremental_store import progress, window_statuses
from src.analysis.application.n4_directed_coverage import (
    CLOSED_RECOVERY_STOPS,
    RECOVERY_REASONS,
    build_directed_prompt,
    checkpoint,
    enforce_risk_states,
    reported_pages,
    section_coverage,
)
from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.analysis.domain.n4_failure_kinds import derive_n4_coverage_status
from src.core.ai.review.contracts import (
    OutputTruncated,
    ReviewProvider,
    ReviewResult,
    ReviewRoute,
    ReviewTask,
    T,
)
from src.core.ai.review.n4_spend_ledger import N4SpendLedger
from src.core.ai.review.prompts.review_global_v1 import (
    Playbook,
    Quote,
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
from src.core.ai.review.service import ReviewService
from src.core.ai.review.spend import (
    N4Findings,
    ReplayedReview,
    ReviewBudgetExceeded,
    ReviewReconciliation,
    SpendRecord,
)
from src.core.ai.review.verification import QuoteVerification, verify_finding
from src.documents.domain.quote_page_locator import PageSpan

if TYPE_CHECKING:
    from src.analysis.application.n4_incremental_runner import N4RunOutcome

_log = logging.getLogger(__name__)


@contextlib.contextmanager
def _timed_step(step: str, **fields: object) -> Iterator[None]:
    """Structured duration log for pre-provider steps (diagnoses silent gaps)."""
    t0 = time.monotonic()
    try:
        yield
    finally:
        _log.info("n4_global_review_step", extra={
            "step": step, "duration_ms": int((time.monotonic() - t0) * 1000), **fields,
        })
_SEVERITY = {"CRITICA": "CRITICAL", "ALTA": "HIGH", "MEDIA": "MEDIUM", "BAJA": "LOW"}
_SLUG = re.compile(r"[a-z0-9_]+")


class GlobalReviewBlocked(RuntimeError):
    """No new model request is allowed with an invalid profile or provenance."""


def parse_review_profile(raw: str | None) -> Playbook:
    """No implicit sector or law selection; the default is core alone."""
    try:
        profile = json.loads(raw) if raw is not None else {}
        if not isinstance(profile, dict) or set(profile) - {"packs", "jurisdiction"}:
            raise ValueError
        packs = profile.get("packs", [])
        law = profile.get("jurisdiction")
        if (
            not isinstance(packs, list)
            or any(not isinstance(p, str) or not _SLUG.fullmatch(p) for p in packs)
            or len(set(packs)) != len(packs)
            or (law is not None and (not isinstance(law, str) or not _SLUG.fullmatch(law)))
        ):
            raise ValueError
        return load_playbook(tuple(packs), law)
    except (ValueError, KeyError, TypeError, OSError):
        raise GlobalReviewBlocked("invalid C2PRO_REVIEW_PROFILE") from None


@dataclass(frozen=True)
class GlobalReviewSettings:
    route: ReviewRoute
    initial_output_tokens: int
    timeout_s: float
    max_input_tokens: int

    @classmethod
    def from_config(
        cls, route_json: str | None, output_tokens: str | None, timeout_s: str | None,
    ) -> GlobalReviewSettings:
        try:
            raw = json.loads(route_json or "")
            if not isinstance(raw, dict) or raw.get("provider") != "openai" or raw.get("model") != "gpt-6.2-sol":
                raise ValueError
            route = ReviewRoute(
                "openai", raw["model"], raw["context_tokens"], raw["output_tokens"],
                Decimal(str(raw["input_usd_m"])), Decimal(str(raw["output_usd_m"])),
                long_context_threshold_tokens=raw["long_context_threshold_tokens"],
                long_input_usd_m=Decimal(str(raw["long_input_usd_m"])),
                long_output_usd_m=Decimal(str(raw["long_output_usd_m"])),
            )
            # Require explicit capabilities and prices: do not infer a flat
            # tariff or silently use the old window output limit.
            input_limit = raw["max_input_tokens"]
            if output_tokens is None:
                raise ValueError
            initial = int(output_tokens)
            seconds = float(timeout_s) if timeout_s is not None else 900.0
            if (
                type(input_limit) is not int or not 0 < input_limit <= route.context_tokens
                or input_limit + route.output_tokens > route.context_tokens
                or route.long_context_threshold_tokens is None
                or not 0 < route.long_context_threshold_tokens < input_limit
                or not 0 < initial <= route.output_tokens
                or not math.isfinite(seconds) or seconds <= 0
            ):
                raise ValueError
            return cls(route, initial, seconds, input_limit)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            raise GlobalReviewBlocked("explicit global review route or timeout invalid") from None


def map_page_spans_to_projection(
    spans: Sequence[PageSpan], source_length: int, original_length: int,
    mapper: Callable[[int, int], tuple[int, int]],
) -> list[PageSpan]:
    """Invert the WP5 half-open mapper only at exact physical page boundaries.

    A redaction crossing a page boundary cannot be assigned a physical page.
    The existing N2 source attestation and WP5 mapper must both be available.
    """
    if mapper(0, 0) != (0, 0) or mapper(source_length, source_length) != (
        original_length, original_length,
    ):
        raise GlobalReviewBlocked("N2 page offset map does not cover the source")

    def boundary(original: int) -> int:
        lo, hi = 0, source_length
        while lo < hi:
            mid = (lo + hi) // 2
            start, _ = mapper(mid, mid)
            if start < original:
                lo = mid + 1
            else:
                hi = mid
        if mapper(lo, lo) != (original, original):
            raise GlobalReviewBlocked("N2 replacement crosses a physical page boundary")
        return lo

    result = []
    for span in spans:
        left, right = boundary(span.start_offset), boundary(span.end_offset)
        if left >= right or mapper(left, right) != (span.start_offset, span.end_offset):
            raise GlobalReviewBlocked("N2 physical page span cannot be inverted exactly")
        result.append(PageSpan(span.page, left, right))
    return result


@dataclass(frozen=True)
class PhysicalPages:
    text: tuple[str, ...]
    spans: tuple[PageSpan, ...]


def physical_pages(
    source: str, spans: Sequence[PageSpan], page_count: int,
) -> PhysicalPages:
    """Retain every source character, including separators and empty pages.

    Non-whitespace text without a trusted physical page is a hard preflight
    error, not a document silently shortened to fit the global prompt.
    """
    if type(page_count) is not int or page_count < 1 or not spans:
        raise GlobalReviewBlocked("physical page map required")
    pages = [""] * page_count
    cursor = 0
    previous_page = 0
    for span in spans:
        if (
            not previous_page < span.page <= page_count
            or not cursor <= span.start_offset < span.end_offset <= len(source)
            or source[cursor:span.start_offset].strip()
        ):
            raise GlobalReviewBlocked("physical page map has untrusted or missing text")
        # Whitespace-only inter-page separators remain part of the full N2
        # input; append to the preceding page, or the first leading page.
        if previous_page:
            pages[previous_page - 1] += source[cursor:span.start_offset]
        else:
            pages[span.page - 1] += source[cursor:span.start_offset]
        pages[span.page - 1] += source[span.start_offset:span.end_offset]
        cursor, previous_page = span.end_offset, span.page
    if source[cursor:].strip():
        raise GlobalReviewBlocked("physical page map omits source text")
    pages[previous_page - 1] += source[cursor:]
    if "".join(pages) != source:
        raise GlobalReviewBlocked("physical page reconstruction changed N2 text")
    return PhysicalPages(tuple(pages), tuple(spans))


class ReviewInputLimitExceeded(GlobalReviewBlocked):
    """Counted input exceeds the independently configured provider limit."""


class TimedReviewProvider:
    """Bound each provider operation, including the reserved generation.

    WP1 marks an interrupted paid attempt UNKNOWN before propagating the
    timeout; a count timeout occurs before any generation reservation.
    """

    def __init__(self, provider: ReviewProvider, timeout_s: float, max_input_tokens: int) -> None:
        self.provider = provider
        self.route = provider.route
        self.timeout_s = timeout_s
        self.max_input_tokens = max_input_tokens

    async def count_tokens(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> int:
        with _timed_step("token_count", model=model, prompt_chars=len(system_prompt) + len(user_prompt)):
            counted = await asyncio.wait_for(self.provider.count_tokens(
                system_prompt=system_prompt, user_prompt=user_prompt,
                output_schema=output_schema, model=model, max_output_tokens=max_output_tokens,
            ), timeout=self.timeout_s)
        if counted > self.max_input_tokens or counted + max_output_tokens > self.route.context_tokens:
            raise ReviewInputLimitExceeded("global review exceeds configured input/context limit")
        return counted

    async def review(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[T], model: str, max_output_tokens: int,
    ) -> ReviewResult[T]:
        return await asyncio.wait_for(self.provider.review(
            system_prompt=system_prompt, user_prompt=user_prompt,
            output_schema=output_schema, model=model, max_output_tokens=max_output_tokens,
        ), timeout=self.timeout_s)


class FindingRejected(ValueError):
    """Bounded reason code; never contains a provider quote or prompt."""


@dataclass(frozen=True)
class ReviewEvidenceContext:
    """Original pre-N2 text and exact WP5 projection provenance; local only."""

    original: str
    pages: PhysicalPages
    redactions: list[dict[str, Any]]
    projection_to_original: Callable[[int, int], tuple[int, int]]

    def offsets(self) -> dict[int, int]:
        offset = 0
        result = {}
        for page, body in enumerate(self.pages.text, 1):
            result[page] = offset
            offset += len(body)
        if "".join(self.pages.text) != self.original:
            raise GlobalReviewBlocked("original physical page reconstruction changed source")
        return result

    def validate_projection(self, source: str, pages: PhysicalPages) -> dict[int, int]:
        """Validate document-wide invariants before any paid generation."""
        offsets = self.offsets()
        page_count = len(self.pages.text)
        if (
            len(pages.text) != page_count
            or physical_pages(self.original, self.pages.spans, page_count) != self.pages
            or physical_pages(source, pages.spans, page_count) != pages
            or tuple(span.page for span in pages.spans) != tuple(span.page for span in self.pages.spans)
        ):
            raise GlobalReviewBlocked("verification and projection page identity mismatch")
        if (
            self.projection_to_original(0, 0) != (0, 0)
            or self.projection_to_original(len(source), len(source)) != (len(self.original), len(self.original))
            or any(
                self.projection_to_original(projected.start_offset, projected.end_offset)
                != (original.start_offset, original.end_offset)
                for projected, original in zip(pages.spans, self.pages.spans, strict=True)
            )
        ):
            raise GlobalReviewBlocked("verification and projection page offsets mismatch")
        return offsets


def _verified_reference(
    quote: Quote, result: QuoteVerification, *, source: str, pages: PhysicalPages,
    original: ReviewEvidenceContext, original_offsets: dict[int, int],
    revision_id: str, source_sha: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """WP4.1 decides acceptance and original location; N2 anchors only exact literals."""
    metadata: dict[str, Any] = {
        "text": quote.text, "clause": quote.clause_ref, "status": result.status,
        "claimed_page": result.claimed_page, "actual_page": result.actual_page,
        "actual_pages": list(result.actual_pages),
        "original_spans": [{"page": span.page, "start": span.start, "end": span.end}
                           for span in result.spans],
        "ambiguous": result.ambiguous, "occurrences": result.occurrences,
        "analysis_span": None,
    }
    ref: dict[str, Any] = {
        "source_kind": "MODEL_SAFE_PROJECTION", "source_sha256": source_sha,
        "document_revision_id": revision_id, "analysis_span": None,
        "evidence_status": "MISSING_SOURCE_QUOTE",
    }
    if result.status == "NOT_VERIFIED":
        metadata["evidence_status"] = ref["evidence_status"]
        return ref, metadata
    if not result.spans or result.actual_page is None:
        raise FindingRejected("VERIFICATION_PROVENANCE_INCONSISTENT")
    if (
        result.actual_page != result.spans[0].page
        or tuple(span.page for span in result.spans) != result.actual_pages
        or (result.start, result.end) != (result.spans[0].start, result.spans[0].end)
        or any(
            type(span.page) is not int or span.page not in original_offsets
            or type(span.start) is not int or type(span.end) is not int
            or not 0 <= span.start < span.end <= len(original.pages.text[span.page - 1])
            for span in result.spans
        )
    ):
        raise FindingRejected("VERIFICATION_PROVENANCE_INCONSISTENT")
    ref.update(
        source_kind="ORIGINAL_DOCUMENT",
        source_sha256=sha256(original.original.encode()).hexdigest(),
        projection_sha256=source_sha,
        original_sha256=sha256(original.original.encode()).hexdigest(),
        evidence_status="VERIFIED_ORIGINAL_PAGE",
        original_spans=metadata["original_spans"],
        actual_page=result.actual_page, actual_pages=metadata["actual_pages"],
        ambiguous=result.ambiguous,
    )
    # Do not reverse-map WP4.1's original offsets. Only a literal found in
    # N2 may be assigned an N2 span, and WP5 must prove that this is precisely
    # the occurrence selected by WP4.1 (including duplicate/masked quotes).
    first, last = result.spans[0], result.spans[-1]
    absolute = [
        (original_offsets[span.page] + span.start, original_offsets[span.page] + span.end)
        for span in result.spans
    ]
    # A single N2 anchor is possible across consecutive pages only if the
    # original selected spans are continuous apart from whitespace. Header/
    # footer omissions remain original-only evidence, never a synthetic span.
    if last.page <= len(pages.text) and all(
        end <= start and not original.original[end:start].strip()
        for (_, end), (start, _) in zip(absolute, absolute[1:], strict=False)
    ):
        base = sum(len(part) for part in pages.text[:first.page - 1])
        limit = sum(len(part) for part in pages.text[:last.page])
        target = (absolute[0][0], absolute[-1][1])
        cursor = base
        while (start := source.find(quote.text, cursor, limit)) >= 0:
            end = start + len(quote.text)
            if original.projection_to_original(start, end) == target:
                ref.update(source_kind="MODEL_SAFE_PROJECTION", source_sha256=source_sha,
                           evidence_status="EXACT_MODEL_SAFE_MATCH", analysis_span=[start, end])
                metadata["analysis_span"] = [start, end]
                break
            cursor = start + 1
    metadata["evidence_status"] = ref["evidence_status"]
    metadata["original_sha256"] = ref["original_sha256"]
    return ref, metadata


def _candidate(
    finding: ReviewFinding, *, source: str, pages: PhysicalPages, original: ReviewEvidenceContext,
    original_offsets: dict[int, int], revision_id: str, source_sha: str,
) -> dict[str, Any]:
    if not finding.title.strip() or not finding.analysis.strip() or not finding.negotiation_ask.strip():
        raise FindingRejected("EMPTY_FINDING_TEXT")
    if finding.finding_type == "AUSENCIA" and (
        finding.epc_control_id is None or not all(s.strip() for s in finding.sections_reviewed)
    ):
        raise FindingRejected("ABSENCE_WITHOUT_CONTROL_OR_SECTIONS")
    verification = verify_finding(
        finding.quotes, dict(enumerate(original.pages.text, 1)), original.redactions,
        analysis=finding.analysis, original_document_text=original.original, page_offsets=original_offsets,
    )
    if len(verification.quotes) != len(finding.quotes):
        raise FindingRejected("VERIFICATION_PROVENANCE_INCONSISTENT")
    pairs = [
        _verified_reference(q, result, source=source, pages=pages, original=original,
                            original_offsets=original_offsets, revision_id=revision_id, source_sha=source_sha)
        for q, result in zip(finding.quotes, verification.quotes, strict=True)
    ]
    if finding.finding_type == "INCOHERENCIA" and verification.cross_check_status == "VERIFIED" and len({
        tuple((span.page, span.start, span.end) for span in result.spans)
        for result in verification.quotes
    }) < 2:
        raise FindingRejected("INCOHERENCIA_WITHOUT_DISTINCT_QUOTES")
    refs = [ref for ref, _ in pairs]
    citations = [citation for _, citation in pairs]
    # Keep provider-supplied literals as proposals, never retrieve private
    # original text. The bridge only promotes a real exact N2 literal.
    literals = [q.text for q in finding.quotes]
    if not refs:
        # Existing N4 missing-quote reference semantics. Sections reviewed
        # are a model claim, not verified evidence of a literal or absence.
        refs = [{
            "source_kind": "MODEL_SAFE_PROJECTION", "source_sha256": source_sha,
            "document_revision_id": revision_id, "analysis_span": None,
            "evidence_status": "MISSING_SOURCE_QUOTE", "reported_clause_ref": None,
            "quote_sha256": sha256(b"").hexdigest(),
        }]
    control = finding.epc_control_id
    category = EPC_CONTROL_DIMENSIONS[control] if control is not None else "general"
    claim = {
        "title": finding.title.strip(), "category": category, "dimension": category,
        "risk_reason": finding.analysis.strip(),
        "source_quote": literals[0] if literals else None,
        "supporting_quotes": literals[1:],
        "severity_proposed": _SEVERITY[finding.severity],
        "epc_control_id": control,
        "clause_ref": finding.quotes[0].clause_ref if finding.quotes else None,
        "source_evidence_status": refs[0]["evidence_status"],
        "review_status": "PROPOSED",
        "finding_type": finding.finding_type,
        "negotiation_ask": finding.negotiation_ask.strip(),
        "cross_check_status": verification.cross_check_status,
        "verification_citations": citations,
        "verification_warnings": [{"code": w.code, "figure": w.figure} for w in verification.warnings],
        "sections_reviewed": finding.sections_reviewed if finding.finding_type == "AUSENCIA" else [],
    }
    # Bind the complete proposed finding and source evidence. Do not collapse
    # distinct global findings merely because they share a clause or quote.
    key = sha256(json.dumps(
        {"claim": claim, "source_refs": refs},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()
    return {"finding_key": key, "claim": claim, "source_refs": refs}


@dataclass(frozen=True)
class ReviewDiagnostics:
    accepted: int
    rejected: dict[str, int]
    capped: int
    capped_to_none: int
    coverage_problem: str | None
    document_examined_completely: bool
    control_coverage: tuple[tuple[str, str], ...]
    outstanding_references: tuple[str, ...]
    not_verified_findings: int
    partial_findings: int
    not_verified_quotes: int
    ambiguous_quotes: int
    section_coverage: tuple[dict[str, Any], ...] = ()
    directed_passes: int = 0
    page_count: int | None = None


@dataclass(frozen=True)
class ProcessedReview:
    findings: N4Findings
    diagnostics: ReviewDiagnostics


def process_global_output(
    output: ReviewGlobalOutput, *, playbook: Playbook, source: str,
    pages: PhysicalPages, revision_id: str, original: ReviewEvidenceContext,
    allowed_pages: set[int] | None = None, allow_absence: bool = True,
) -> ProcessedReview:
    """Per-item deterministic rejection and caps; coverage never erases items."""
    accepted: dict[str, dict[str, Any]] = {}
    rejected: Counter[str] = Counter()
    capped = 0
    capped_to_none = 0
    source_sha = sha256(source.encode()).hexdigest()
    original_offsets = original.validate_projection(source, pages)
    for item in output.findings:
        if item.finding_type == "AUSENCIA" and not allow_absence:
            rejected["ABSENCE_WITHOUT_WHOLE_DOCUMENT_SCOPE"] += 1
            continue
        if allowed_pages is not None and any(q.page not in allowed_pages for q in item.quotes):
            rejected["QUOTE_OUTSIDE_DIRECTED_SCOPE"] += 1
            continue
        problem = finding_evidence_problem(item)
        if problem:
            rejected[problem] += 1
            continue
        adjusted = cap_absence_severity(item, playbook)
        if adjusted is None:
            capped_to_none += 1
            continue
        if adjusted.severity != item.severity:
            capped += 1
        try:
            candidate = _candidate(adjusted, source=source, pages=pages, original=original,
                                   original_offsets=original_offsets, revision_id=revision_id, source_sha=source_sha)
        except FindingRejected as exc:
            rejected[str(exc)] += 1
            continue
        if allowed_pages is not None and any(
            page not in allowed_pages
            for citation in candidate["claim"]["verification_citations"]
            for page in (citation.get("actual_pages") or [])
        ):
            rejected["QUOTE_OUTSIDE_DIRECTED_SCOPE"] += 1
            continue
        if candidate["finding_key"] in accepted:
            rejected["DUPLICATE_FINDING"] += 1
            continue
        accepted[candidate["finding_key"]] = candidate
    diagnostics = ReviewDiagnostics(
        len(accepted), dict(rejected), capped, capped_to_none, coverage_problem(output),
        output.document_examined_completely,
        tuple(enforce_risk_states(
            ((c.epc_control_id, c.status) for c in output.control_coverage), accepted.values(),
        )),
        tuple(output.outstanding_references),
        sum(c["claim"]["cross_check_status"] == "NOT_VERIFIED" for c in accepted.values()),
        sum(c["claim"]["cross_check_status"] == "PARTIAL" for c in accepted.values()),
        sum(q["status"] == "NOT_VERIFIED" for c in accepted.values()
            for q in c["claim"]["verification_citations"]),
        sum(q["ambiguous"] for c in accepted.values() for q in c["claim"]["verification_citations"]),
    )
    return ProcessedReview(
        N4Findings(
            tuple(accepted.values()),
            # Control coverage and outstanding references are WP7 diagnostics,
            # not a new durable result format in this delivery.
            incomplete_reason=(
                None if output.document_examined_completely else "MODEL_DID_NOT_EXAMINE_WINDOW"
            ),
        ),
        diagnostics,
    )


@dataclass(frozen=True)
class GlobalReviewRun:
    outcome: N4RunOutcome
    diagnostics: ReviewDiagnostics | None
    input_tokens: int | None
    output_tokens: int | None
    settled_cost_usd: Decimal
    latency_ms: int
    open_reservations: int

    def result_snapshot(self, *, playbook: Playbook, source_sha256: str) -> dict[str, Any] | None:
        """Private, run-pinned diagnostic for the existing result artifact.

        A replay with no recovered diagnostic must not invent coverage or
        overwrite an earlier observation. Candidate persistence remains N4's.
        """
        diag = self.diagnostics
        if diag is None:
            return None
        controls = [control for control, _status in diag.control_coverage]
        return {
            "schema": "n4_review_diagnostics/v1",
            "engine": "review_global_v1",
            "run_id": str(self.outcome.run_id),
            "source_sha256": source_sha256,
            "profile": json.dumps({"packs": list(playbook.packs), "jurisdiction": playbook.jurisdiction},
                                  sort_keys=True, separators=(",", ":")),
            "complete": (
                self.outcome.status == "COMPLETE"
                and self.outcome.persisted_result_windows == self.outcome.total_windows
                and self.open_reservations == 0
                and diag.document_examined_completely
                and diag.coverage_problem is None
                and len(controls) == len(EPC_CONTROL_DIMENSIONS)
                and set(controls) == set(EPC_CONTROL_DIMENSIONS)
            ),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "settled_cost_usd": str(self.settled_cost_usd),
            "latency_ms": self.latency_ms,
            "open_reservations": self.open_reservations,
            "diagnostics": {
                "accepted": diag.accepted,
                "rejected": dict(diag.rejected),
                "capped": diag.capped,
                "capped_to_none": diag.capped_to_none,
                "coverage_problem": diag.coverage_problem,
                "document_examined_completely": diag.document_examined_completely,
                "control_coverage": [list(row) for row in diag.control_coverage],
                "outstanding_references": list(diag.outstanding_references),
                "not_verified_findings": diag.not_verified_findings,
                "partial_findings": diag.partial_findings,
                "not_verified_quotes": diag.not_verified_quotes,
                "ambiguous_quotes": diag.ambiguous_quotes,
                "section_coverage": list(diag.section_coverage),
                "directed_passes": diag.directed_passes,
                **({"page_count": diag.page_count} if diag.page_count is not None else {}),
            },
        }


async def run_global_review(
    *, ledger: N4SpendLedger, provider: ReviewProvider, settings: GlobalReviewSettings,
    playbook: Playbook, project_id: UUID, source: str, pages: PhysicalPages,
    original: ReviewEvidenceContext, run_cap: Decimal, call_cap: Decimal,
) -> GlobalReviewRun:
    """Execute one global task, with WP1's sole length retry and N4 persistence."""
    from src.analysis.application.n4_incremental_runner import N4RunOutcome

    started = time.monotonic()
    with _timed_step("source_page_validation", source_chars=len(source), pages=len(pages.text)):
        if provider.route != settings.route or "".join(pages.text) != source:
            raise GlobalReviewBlocked("global route or physical pages differ from pinned input")
        if ledger.per_call_cap_usd != call_cap or ledger.source_sha != sha256(source.encode()).hexdigest():
            raise GlobalReviewBlocked("global ledger cap or source differs from pinned input")
        original.validate_projection(source, pages)
    with _timed_step("prompt_build"):
        version = prompt_version(playbook)
        system = build_system_prompt(playbook)
        user = build_user_prompt(document_label="Documento contractual", pages=list(pages.text))
    config = sha256(json.dumps({
        "engine": "review_global_v1", "prompt_version": version,
        "verification_contract": "wp4.1",
        "original_sha256": sha256(original.original.encode()).hexdigest(),
        "system_sha": sha256(system.encode()).hexdigest(),
        "user_sha": sha256(user.encode()).hexdigest(),
        "schema_sha": sha256(json.dumps(ReviewGlobalOutput.model_json_schema(),
                                         sort_keys=True).encode()).hexdigest(),
        "model": settings.route.model, "provider": settings.route.provider,
        "input_usd_m": str(settings.route.input_usd_m),
        "output_usd_m": str(settings.route.output_usd_m),
        "long_context_threshold_tokens": settings.route.long_context_threshold_tokens,
        "long_input_usd_m": str(settings.route.long_input_usd_m),
        "long_output_usd_m": str(settings.route.long_output_usd_m),
        "max_input_tokens": settings.max_input_tokens,
        "context_tokens": settings.route.context_tokens,
        "model_max_output_tokens": settings.route.output_tokens,
        "initial_output_tokens": settings.initial_output_tokens, "timeout_s": settings.timeout_s,
        "run_cap": str(run_cap), "call_cap": str(call_cap),
    }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    with _timed_step("ledger_create_run"):
        run_id = await ledger.create_global_run(
            model_safe_text=source, project_id=project_id, config_sha256=config,
            budget_cap_usd=run_cap,
        )
    task = ReviewTask(run_id, ledger.authority.document_id, "n4-global-coverage", settings.route.model, version)
    service = ReviewService(
        TimedReviewProvider(provider, settings.timeout_s, settings.max_input_tokens), ledger,
    )
    stopped: str | None = None
    all_pages = set(range(1, len(pages.text) + 1))

    async def receipts() -> list[tuple[int, SpendRecord]]:
        return [(attempt, record) for attempt in task.attempts
                if (record := await ledger.lookup(task, attempt)) is not None]

    records_by_attempt = await receipts()
    if not records_by_attempt:
        next_attempt: int | None = 1
    else:
        next_attempt = None
    prior: N4Findings | None = None
    while True:
        if records_by_attempt:
            last_attempt, last = records_by_attempt[-1]
            prior = last.findings
            stopped = last.blocked_reason
            if (last.status == "SETTLED" and stopped in RECOVERY_REASONS
                    and prior is not None and prior.coverage_snapshot is not None
                    and not prior.coverage_snapshot.get("finalized")
                    and prior.coverage_snapshot.get("not_examined") and last_attempt < 4):
                next_attempt = 3 if last_attempt <= 2 else 4
            else:
                next_attempt = None
        if next_attempt is None:
            break
        directed = next_attempt >= 3
        target = set(prior.coverage_snapshot["not_examined"]) if directed and prior and prior.coverage_snapshot else all_pages
        scoped_user = build_directed_prompt(pages.text, target) if directed else user
        scoped_system = system + (
            "\nPASE DIRIGIDO: las reglas de lectura completa se refieren solo al cuerpo objetivo; "
            "el índice no es evidencia ni texto examinado." if directed else ""
        )

        def mapping(
            output: ReviewGlobalOutput, target: set[int] = target,
            directed: bool = directed, prior: N4Findings | None = prior,
        ) -> N4Findings:
            # Partial or scoped reads cannot establish a document-wide absence.
            processed = process_global_output(
                output, playbook=playbook, source=source, pages=pages,
                revision_id=str(ledger.authority.revision_id), original=original,
                allowed_pages=target if directed else None,
                allow_absence=not directed and reported_pages(output, target) == all_pages,
            )
            return checkpoint(
                output=output, findings=processed.findings, diagnostics=asdict(processed.diagnostics),
                prior=prior if directed else None, scope=target, page_count=len(pages.text),
            )

        try:
            result = await service.execute(
                task=task, system_prompt=scoped_system, user_prompt=scoped_user,
                output_schema=ReviewGlobalOutput, max_output_tokens=settings.initial_output_tokens,
                map_findings=mapping, directed_attempt=next_attempt if directed else None,
            )
            if isinstance(result, ReviewReconciliation):
                stopped = result.record.blocked_reason or "EXISTING_RESERVATION_REQUIRES_RECONCILIATION"
            elif isinstance(result, ReplayedReview):
                stopped = result.record.blocked_reason
        except ReviewBudgetExceeded:
            stopped = "BUDGET_OR_RESERVATION_UNAVAILABLE"
            break
        except OutputTruncated:
            stopped = "REVIEW_OUTPUT_TRUNCATED"
            break
        except TimeoutError:
            stopped = "REVIEW_TIMEOUT"
            break
        except ReviewInputLimitExceeded:
            stopped = "REVIEW_INPUT_LIMIT_EXCEEDED"
            break
        records_by_attempt = await receipts()
        next_attempt = None

    records_by_attempt = await receipts()
    records = [record for _, record in records_by_attempt]
    latest = records[-1] if records else None
    persisted_findings = latest.findings if latest is not None else None
    snap = persisted_findings.coverage_snapshot if persisted_findings is not None else None
    if (
        latest is not None and latest.status == "SETTLED" and isinstance(snap, dict)
        and not snap.get("finalized")
        and latest.blocked_reason in CLOSED_RECOVERY_STOPS
        and not any(r.status in ("RESERVED", "UNKNOWN") for r in records)
    ):
        await ledger.finalize_global_coverage(task, records_by_attempt[-1][0], stop_reason=stopped)
        records_by_attempt = await receipts()
        records = [record for _, record in records_by_attempt]
        latest = records[-1]
        persisted_findings = latest.findings
        snap = persisted_findings.coverage_snapshot if persisted_findings is not None else None
    diagnostic = None
    if isinstance(snap, dict) and persisted_findings is not None:
        diagnostic = ReviewDiagnostics(
            accepted=snap["accepted"], rejected=snap["rejected"], capped=snap["capped"],
            capped_to_none=snap["capped_to_none"], coverage_problem=snap["coverage_problem"],
            document_examined_completely=not snap["not_examined"],
            control_coverage=tuple(tuple(row) for row in snap["control_coverage"]),
            outstanding_references=persisted_findings.unresolved_refs,
            not_verified_findings=snap["not_verified_findings"], partial_findings=snap["partial_findings"],
            not_verified_quotes=snap["not_verified_quotes"], ambiguous_quotes=snap["ambiguous_quotes"],
            section_coverage=tuple(section_coverage(snap["examined"], snap["not_examined"])),
            directed_passes=snap["directed_passes"],
            page_count=len(pages.text),
        )
    async with ledger.sessions() as session, session.begin():
        await ledger._context(session)
        current = await progress(session, tenant_id=ledger.authority.tenant_id, run_id=run_id)
        statuses = await window_statuses(session, tenant_id=ledger.authority.tenant_id, run_id=run_id)
    examined, total = int(current["examined_windows"]), int(current["total_windows"])
    gaps = tuple(sorted(ordinal for ordinal, status in statuses.items() if status == "BLOCKED"))
    persisted = any(record.findings is not None for record in records)
    outcome = N4RunOutcome(
        run_id=run_id, status=str(current["status"]), examined_windows=examined,
        total_windows=total, stopped_reason=stopped,
        settled_receipt_windows=int(any(record.status == "SETTLED" for record in records)),
        persisted_result_windows=int(persisted),
        blocked_result_windows=int(persisted and bool(gaps)),
        coverage_status=derive_n4_coverage_status(
            total_windows=total, examined_windows=examined, gap_windows=gaps,
        ), gap_windows=gaps,
    )
    inputs = [r.observed_usage.input_tokens if r.observed_usage else None for r in records]
    outputs = [r.observed_usage.output_tokens if r.observed_usage else None for r in records]
    cost = sum((r.spent_usd for r in records if r.spent_usd is not None), Decimal(0))
    open_reservations = sum(r.status in ("UNKNOWN", "RESERVED") for r in records)
    # A paid, validated partial result is reviewable only when every financial
    # liability is closed. Keep the actual ledger PARTIAL, never fake EXAMINED.
    if (
        outcome.status == "PARTIAL" and diagnostic is not None and diagnostic.coverage_problem
        and latest is not None and latest.status == "SETTLED"
        and latest.blocked_reason in CLOSED_RECOVERY_STOPS and open_reservations == 0
    ):
        from dataclasses import replace

        from src.analysis.domain.n4_failure_kinds import N4CoverageStatus

        outcome = replace(outcome, coverage_status=N4CoverageStatus.COMPLETE_WITH_GAPS)
    report = GlobalReviewRun(
        outcome, diagnostic,
        sum(n for n in inputs if n is not None) if inputs and None not in inputs else None,
        sum(n for n in outputs if n is not None) if outputs and None not in outputs else None,
        cost, int((time.monotonic() - started) * 1000), open_reservations,
    )
    _log.info("n4_global_review_run", extra={
        "run_id": str(run_id), "model": settings.route.model, "status": outcome.status,
        "input_tokens": report.input_tokens, "output_tokens": report.output_tokens,
        "settled_cost_usd": str(cost), "latency_ms": report.latency_ms,
        "open_reservations": open_reservations,
        "model_identity_status": (
            "MODEL_UNVERIFIED" if any(r.blocked_reason == "MODEL_UNVERIFIED" for r in records)
            else "OBSERVED" if records and all(r.observed_usage and r.observed_usage.model for r in records)
            else "UNAVAILABLE"
        ),
        "accepted_findings": diagnostic.accepted if diagnostic else (
            next((len(r.findings.findings) for r in reversed(records) if r.findings is not None), None)
        ),
        "rejected_by_reason": diagnostic.rejected if diagnostic else None,
        "capped_findings": diagnostic.capped if diagnostic else None,
        "capped_to_none": diagnostic.capped_to_none if diagnostic else None,
        "coverage_problem": diagnostic.coverage_problem if diagnostic else None,
        "control_coverage": diagnostic.control_coverage if diagnostic else None,
        "outstanding_reference_count": len(diagnostic.outstanding_references) if diagnostic else None,
        "document_examined_completely": diagnostic.document_examined_completely if diagnostic else None,
        "not_verified_findings": diagnostic.not_verified_findings if diagnostic else None,
        "partial_findings": diagnostic.partial_findings if diagnostic else None,
        "not_verified_quotes": diagnostic.not_verified_quotes if diagnostic else None,
        "ambiguous_quotes": diagnostic.ambiguous_quotes if diagnostic else None,
        "diagnostics_available": diagnostic is not None,
    })
    return report
