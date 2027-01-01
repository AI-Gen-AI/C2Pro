"""WP3 pure and simulated provider checks; no credentials or real calls."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from hashlib import sha256
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.application.n4_global_review import (
    GlobalReviewBlocked,
    GlobalReviewSettings,
    ReviewEvidenceContext,
    ReviewInputLimitExceeded,
    TimedReviewProvider,
    map_page_spans_to_projection,
    parse_review_profile,
    physical_pages,
    process_global_output,
)
from src.analysis.domain.contracts import RiskItem
from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.core.ai.review.contracts import ReviewReceipt, ReviewResult, ReviewTask
from src.core.ai.review.prompts.review_global_v1 import ReviewGlobalOutput
from src.core.ai.review.service import ReviewService
from src.core.ai.review.spend import ReviewReconciliation
from src.documents.domain.quote_page_locator import PageSpan
from tests.unit.core.ai.review.test_review import FakeLedger

pytestmark = pytest.mark.unit
_P1 = "Synthetic payment is due in thirty days."
_P2 = "Synthetic payment is due in sixty days."
_SOURCE = _P1 + "\n\n" + _P2
_SPANS = [PageSpan(1, 0, len(_P1)), PageSpan(2, len(_P1) + 2, len(_SOURCE))]
_REVISION = str(uuid4())


def _finding(kind, *, quotes=None, control="EPC-02", severity="CRITICA", sections=None):
    return {
        "finding_type": kind, "title": f"Synthetic {kind}", "analysis": "Synthetic consequence",
        "quotes": quotes or [], "severity": severity, "epc_control_id": control,
        "negotiation_ask": "Synthetic change", "sections_reviewed": sections or [],
    }


def _quote(text, page, clause="4"):
    return {"text": text, "page": page, "clause_ref": clause}


def _output(findings, *, coverage=True, examined=True):
    return ReviewGlobalOutput.model_validate({
        "document_examined_completely": examined,
        "examined_page_ranges": [{"page_start": 1, "page_end": 2}] if examined else [{"page_start": 1, "page_end": 1}],
        "findings": findings,
        "control_coverage": [
            {"epc_control_id": cid, "status": "NO_APLICA", "clause_refs": [], "note": "Synthetic"}
            for cid in EPC_CONTROL_DIMENSIONS
        ] if coverage else [],
        "outstanding_references": ["Synthetic annex"],
    })


def _process(output):
    pages = physical_pages(_SOURCE, _SPANS, 2)
    return process_global_output(
        output, playbook=parse_review_profile(None), source=_SOURCE,
        pages=pages, revision_id=_REVISION,
        original=ReviewEvidenceContext(_SOURCE, pages, [], lambda start, end: (start, end)),
    )


def _settings(timeout=None):
    return GlobalReviewSettings.from_config(json.dumps({
        "provider": "openai", "model": "gpt-6.2-sol", "context_tokens": 100000,
        "output_tokens": 512, "max_input_tokens": 99488,
        "input_usd_m": "2", "output_usd_m": "10",
        "long_context_threshold_tokens": 50000, "long_input_usd_m": "4", "long_output_usd_m": "15",
    }), "64", timeout)


def test_profile_default_core_and_explicit_pack_law():
    core = parse_review_profile(None)
    assert len(core.controls) == 20
    assert core.packs == () and core.jurisdiction is None
    explicit = parse_review_profile('{"packs":["energia_planta"],"jurisdiction":"es"}')
    assert explicit.packs == ("energia_planta",) and explicit.jurisdiction == "es"
    assert len(explicit.controls) == 20 and explicit.fingerprint != core.fingerprint


@pytest.mark.parametrize("value", ['[]', '{"packs":"energia_planta"}', '{"packs":["../core_general"]}',
                                  '{"jurisdiction":"unknown"}', '{"packs":["energia_planta","energia_planta"]}'])
def test_invalid_profile_blocks(value):
    with pytest.raises(GlobalReviewBlocked):
        parse_review_profile(value)


def test_settings_timeout_and_explicit_route():
    assert _settings().timeout_s == 900
    assert _settings("1200").timeout_s == 1200
    assert _settings().route.model == "gpt-6.2-sol"
    with pytest.raises(GlobalReviewBlocked):
        _settings("nan")
    with pytest.raises(GlobalReviewBlocked):
        GlobalReviewSettings.from_config(None, None, None)


def test_physical_pages_retain_source_and_empty_pages():
    pages = physical_pages(_SOURCE, [PageSpan(1, 0, len(_P1)),
                                   PageSpan(3, len(_P1) + 2, len(_SOURCE))], 3)
    assert pages.text == (_P1 + "\n\n", "", _P2)
    assert "".join(pages.text) == _SOURCE
    with pytest.raises(GlobalReviewBlocked):
        physical_pages(_SOURCE, _SPANS[:1], 2)


def test_map_redaction_to_physical_page_boundaries():
    # Synthetic replacement [4:14] in projection maps to [4:24] original.
    def mapper(start, end):
        def bound(pos, is_end):
            if pos <= 4:
                return pos
            if pos < 14:
                return 24 if is_end else 4
            return pos + 10
        return bound(start, False), bound(end, True)

    spans = map_page_spans_to_projection([PageSpan(1, 0, 24), PageSpan(2, 24, 30)], 20, 30, mapper)
    assert spans == [PageSpan(1, 0, 14), PageSpan(2, 14, 20)]
    with pytest.raises(GlobalReviewBlocked):
        map_page_spans_to_projection([PageSpan(1, 0, 12), PageSpan(2, 12, 30)], 20, 30, mapper)


def test_three_finding_types_and_caps():
    result = _process(_output([
        _finding("RIESGO", quotes=[_quote(_P1, 1)], severity="ALTA"),
        _finding("INCOHERENCIA", quotes=[_quote(_P1, 1), _quote(_P2, 2)], control="EPC-04"),
        _finding("AUSENCIA", control="EPC-05", sections=["Synthetic section"]),
        _finding("AUSENCIA", control="EPC-03", sections=["Synthetic section"]),
    ]))
    claims = {f["claim"]["finding_type"]: f for f in result.findings.findings}
    assert set(claims) == {"RIESGO", "INCOHERENCIA", "AUSENCIA"}
    risk = claims["RIESGO"]["claim"]
    assert risk["category"] == "BUDGET" and risk["severity_proposed"] == "HIGH"
    assert risk["risk_reason"] == "Synthetic consequence"
    assert risk["source_quote"] == _P1 and risk["clause_ref"] == "4"
    assert risk["negotiation_ask"] == "Synthetic change"
    assert risk["cross_check_status"] == "VERIFIED" and risk["epc_control_id"] == "EPC-02"
    incoherence = claims["INCOHERENCIA"]
    assert incoherence["claim"]["supporting_quotes"] == [_P2]
    assert len(incoherence["source_refs"]) == 2
    assert incoherence["source_refs"][1]["analysis_span"] == [len(_P1) + 2, len(_SOURCE)]
    absence = claims["AUSENCIA"]
    assert absence["claim"]["severity_proposed"] == "LOW"
    assert absence["claim"]["source_quote"] is None
    assert absence["source_refs"][0]["evidence_status"] == "MISSING_SOURCE_QUOTE"
    assert absence["source_refs"][0]["analysis_span"] is None
    assert absence["claim"]["sections_reviewed"] == ["Synthetic section"]
    assert result.diagnostics.accepted == 3 and result.diagnostics.capped == 1
    assert result.diagnostics.capped_to_none == 1
    assert len(result.diagnostics.control_coverage) == 20
    assert result.diagnostics.outstanding_references == ("Synthetic annex",)
    assert result.findings.unresolved_refs == ()
    assert all(f["source_refs"][0]["source_sha256"] == sha256(_SOURCE.encode()).hexdigest()
               for f in result.findings.findings)


def test_invalid_evidence_rejects_only_the_finding():
    result = _process(_output([
        _finding("RIESGO"),
        _finding("RIESGO", quotes=[_quote("Invented quote", 1)]),
        _finding("RIESGO", quotes=[_quote(_P1, 2)]),
        _finding("INCOHERENCIA", quotes=[_quote(_P1, 1), _quote(_P1, 1)]),
        _finding("AUSENCIA", sections=[]),
        _finding("AUSENCIA", control=None, sections=["Synthetic section"]),
        _finding("RIESGO", quotes=[_quote(_P2, 2)], severity="BAJA"),
    ], coverage=False))
    assert result.diagnostics.accepted == 3
    assert result.diagnostics.not_verified_findings == 1
    assert result.diagnostics.not_verified_quotes == 1
    assert result.diagnostics.rejected == {
        "RIESGO_WITHOUT_QUOTE": 1,
        "INCOHERENCIA_WITHOUT_DISTINCT_QUOTES": 1, "AUSENCIA_WITHOUT_SECTIONS_REVIEWED": 1,
        "AUSENCIA_WITHOUT_CONTROL": 1,
    }
    assert result.diagnostics.coverage_problem == "CONTROL_COVERAGE_INCOMPLETE_OR_DUPLICATED"
    assert result.findings.incomplete_reason is None


def test_incomplete_document_preserves_proposed_findings_without_certifying_coverage():
    result = _process(_output([_finding("RIESGO", quotes=[_quote(_P1, 1)])], examined=False))
    assert len(result.findings.findings) == 1
    assert result.findings.incomplete_reason == "MODEL_DID_NOT_EXAMINE_WINDOW"


def test_additive_json_contract_does_not_change_legacy_serialization():
    legacy = RiskItem(title="Synthetic", description="Synthetic")
    dump = legacy.model_dump()
    for field in ("finding_type", "epc_control_id", "negotiation_ask", "cross_check_status",
                  "supporting_quotes", "sections_reviewed", "verification_citations",
                  "verification_warnings", "source_evidence_status"):
        assert field not in dump
    item = RiskItem(title="Synthetic", description="Synthetic", finding_type="INCOHERENCIA",
                    epc_control_id="EPC-04", negotiation_ask="Synthetic", supporting_quotes=[_P2])
    assert item.model_dump()["finding_type"] == "INCOHERENCIA"
    assert item.model_dump()["supporting_quotes"] == [_P2]
    assert item.severity is None


class SimulatedProvider:
    def __init__(self, *, slow=False):
        self.route = _settings().route
        self.slow = slow
        self.calls = 0

    async def count_tokens(self, **_kwargs):
        return 40

    async def review(self, **kwargs):
        self.calls += 1
        assert kwargs["output_schema"] is ReviewGlobalOutput
        if self.slow:
            await asyncio.sleep(1)
        result = _output([_finding("RIESGO", quotes=[_quote(_P1, 1)])])
        return ReviewResult(result, ReviewReceipt(
            "openai", self.route.model, 40, 10, self.route.charge(40, 10), "stop", 1,
        ))


@pytest.mark.asyncio
async def test_simulated_provider_mapping_via_review_service():
    provider = SimulatedProvider()
    ledger = FakeLedger()
    task = ReviewTask(uuid4(), uuid4(), "n4-global", provider.route.model, "v1")
    service = ReviewService(TimedReviewProvider(provider, 1, _settings().max_input_tokens), ledger)
    result = await service.execute(
        task=task, system_prompt="synthetic", user_prompt=_SOURCE,
        output_schema=ReviewGlobalOutput, max_output_tokens=64,
        map_findings=lambda output: _process(output).findings,
    )
    assert isinstance(result, ReviewResult)
    assert ledger.records[task.key()].findings.findings[0]["claim"]["finding_type"] == "RIESGO"
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_wall_clock_timeout_keeps_reservation_unknown_without_retry():
    provider = SimulatedProvider(slow=True)
    ledger = FakeLedger()
    task = ReviewTask(uuid4(), uuid4(), "n4-global", provider.route.model, "v1")
    mapper = AsyncMock()
    service = ReviewService(TimedReviewProvider(provider, 0.01, _settings().max_input_tokens), ledger)
    args = {
        "task": task, "system_prompt": "synthetic", "user_prompt": _SOURCE,
        "output_schema": ReviewGlobalOutput, "max_output_tokens": 64,
        "map_findings": mapper,
    }
    with pytest.raises(TimeoutError):
        await service.execute(**args)
    record = ledger.records[task.key()]
    assert record.status == "UNKNOWN" and record.spent_usd is None
    replay = await service.execute(**args)
    assert isinstance(replay, ReviewReconciliation) and replay.record == record
    assert provider.calls == 1 and ledger.holds == 1 and ledger.charges == 0
    mapper.assert_not_called()


def _configured_route():
    # The approved pilot configuration; values belong to the config, not the engine.
    return {
        "provider": "openai", "model": "gpt-6.2-sol", "context_tokens": 1050000,
        "max_input_tokens": 922000, "output_tokens": 128000, "input_usd_m": "2.00",
        "output_usd_m": "10.00", "long_context_threshold_tokens": 272000,
        "long_input_usd_m": "4.00", "long_output_usd_m": "15.00",
    }


def test_configured_route_and_initial_output_cap():
    settings = GlobalReviewSettings.from_config(json.dumps(_configured_route()), "32000", None)
    assert settings.route.context_tokens == 1050000
    assert settings.route.output_tokens == 128000
    assert settings.max_input_tokens == 922000
    assert settings.initial_output_tokens == 32000
    assert min(settings.initial_output_tokens * 2, settings.route.output_tokens) == 64000
    assert settings.route.reserve(100000, 32000) == Decimal("0.572000")
    assert settings.route.reserve(300000, 32000) == Decimal("1.848000")
    assert settings.route.reserve(272000, 32000) == Decimal("0.950400")
    assert settings.route.reserve(272001, 32000) == Decimal("1.724805")


@pytest.mark.parametrize("key", [
    "long_context_threshold_tokens", "long_input_usd_m", "long_output_usd_m",
    "max_input_tokens", "context_tokens", "output_tokens",
])
def test_configured_route_rejects_missing_cap_or_tariff(key):
    route = _configured_route()
    del route[key]
    with pytest.raises(GlobalReviewBlocked):
        GlobalReviewSettings.from_config(json.dumps(route), "32000", None)


def test_configured_route_requires_explicit_initial_output_limit():
    with pytest.raises(GlobalReviewBlocked):
        GlobalReviewSettings.from_config(json.dumps(_configured_route()), None, None)


@pytest.mark.asyncio
async def test_independent_input_limit_blocks_before_reserving_or_calling(monkeypatch):
    settings = GlobalReviewSettings.from_config(json.dumps(_configured_route()), "32000", None)
    provider = SimulatedProvider()
    provider.route = settings.route
    monkeypatch.setattr(provider, "count_tokens", AsyncMock(return_value=922001))
    ledger = FakeLedger()
    task = ReviewTask(uuid4(), uuid4(), "n4-global", provider.route.model, "v1")
    service = ReviewService(TimedReviewProvider(provider, 1, settings.max_input_tokens), ledger)
    with pytest.raises(ReviewInputLimitExceeded):
        await service.execute(
            task=task, system_prompt="synthetic", user_prompt=_SOURCE,
            output_schema=ReviewGlobalOutput, max_output_tokens=settings.initial_output_tokens,
            map_findings=lambda output: _process(output).findings,
        )
    assert ledger.holds == 0 and provider.calls == 0


def _process_original(quote_text, original, *, claimed_page=1, projection=None, redactions=None):
    """Exercise the actual WP4.1 API with synthetic physical pages and N2."""
    from src.anonymizer.application.anonymization_service import map_span_to_original

    source = original if projection is None else projection
    detections = redactions or []
    original_pages = physical_pages(original, [PageSpan(1, 0, len(original))], 1)
    pages = physical_pages(source, [PageSpan(1, 0, len(source))], 1)

    def mapper(start, end):
        return map_span_to_original(start, end, detections) if detections else (start, end)

    return process_global_output(
        _output([_finding("RIESGO", quotes=[_quote(quote_text, claimed_page)])]),
        playbook=parse_review_profile(None), source=source, pages=pages, revision_id=_REVISION,
        original=ReviewEvidenceContext(original, original_pages, detections, mapper),
    )


def test_wp41_normalized_original_keeps_actual_offsets_without_n2_span():
    original = "Synthetic clause. The obliga-\ntion is definitive."
    quote = "The obligation is definitive."
    result = _process_original(quote, original)
    item = result.findings.findings[0]
    citation = item["claim"]["verification_citations"][0]
    ref = item["source_refs"][0]
    start = original.index("The obliga-")
    assert item["claim"]["cross_check_status"] == "VERIFIED"
    assert citation["status"] == "VERIFIED_NORMALIZED"
    assert ref["evidence_status"] == "VERIFIED_ORIGINAL_PAGE"
    assert ref["source_kind"] == "ORIGINAL_DOCUMENT"
    assert citation["actual_page"] == 1
    assert ref["analysis_span"] is None and citation["analysis_span"] is None
    assert citation["original_spans"] == [{"page": 1, "start": start, "end": len(original)}]
    assert ref["original_spans"] == citation["original_spans"]


def test_wp41_corrected_page_uses_real_projection_anchor_when_literal_exists():
    result = _process(_output([_finding("RIESGO", quotes=[_quote(_P2, 1)])]))
    item = result.findings.findings[0]
    citation = item["claim"]["verification_citations"][0]
    ref = item["source_refs"][0]
    assert citation["status"] == "PAGE_CORRECTED"
    assert citation["claimed_page"] == 1 and citation["actual_page"] == 2
    assert ref["evidence_status"] == "EXACT_MODEL_SAFE_MATCH"
    assert ref["analysis_span"] == [len(_P1) + 2, len(_SOURCE)]


def test_wp41_ambiguous_retains_first_real_occurrence_and_warns():
    original = _P1 + "\n" + _P1
    result = _process_original(_P1, original)
    item = result.findings.findings[0]
    citation = item["claim"]["verification_citations"][0]
    assert citation["ambiguous"] is True and citation["occurrences"] == 2
    assert citation["original_spans"] == [{"page": 1, "start": 0, "end": len(_P1)}]
    assert item["source_refs"][0]["analysis_span"] == [0, len(_P1)]
    assert result.diagnostics.ambiguous_quotes == 1


def test_wp41_keeps_not_verified_and_partial_as_proposals():
    result = _process(_output([
        _finding("RIESGO", quotes=[_quote("Invented contractual clause", 1)]),
        _finding("INCOHERENCIA", quotes=[_quote(_P1, 1), _quote("Invented contradictory clause", 2)]),
    ]))
    assert result.diagnostics.accepted == 2 and result.diagnostics.rejected == {}
    assert result.diagnostics.not_verified_findings == 1
    assert result.diagnostics.partial_findings == 1 and result.diagnostics.not_verified_quotes == 2
    for item in result.findings.findings:
        assert item["claim"]["review_status"] == "PROPOSED"
        citation = item["claim"]["verification_citations"][-1]
        ref = item["source_refs"][-1]
        assert citation["status"] == "NOT_VERIFIED" and citation["actual_page"] is None
        assert citation["original_spans"] == [] and citation["analysis_span"] is None
        assert ref["evidence_status"] == "MISSING_SOURCE_QUOTE" and ref["analysis_span"] is None


def test_wp41_redacted_quote_does_not_restore_original_text():
    private = "synthetic@example.test"
    original = "Notice is sent to " + private + " on receipt."
    safe = original.replace(private, "[REDACTED]")
    start = original.index(private)
    detections = [{"text": private, "type": "EMAIL", "start": start, "end": start + len(private)}]
    result = _process_original(safe, original, projection=safe, redactions=detections)
    item = result.findings.findings[0]
    citation = item["claim"]["verification_citations"][0]
    assert citation["status"] in {"VERIFIED_EXACT", "VERIFIED_NORMALIZED"}
    assert item["source_refs"][0]["analysis_span"] == [0, len(safe)]
    assert citation["original_spans"] == [{"page": 1, "start": 0, "end": len(original)}]
    assert private not in json.dumps(item)


def test_wp41_split_quote_excludes_header_footer_without_synthetic_projection_span():
    left = "The guarantee shall be maintained"
    right = "for thirty days."
    bodies = [
        "Synthetic contract\n" + left + "\nConfidential",
        "Synthetic contract\n" + right + "\nConfidential",
        "Synthetic contract\nOther conditions.\nConfidential",
    ]
    original = "\n\n".join(bodies)
    spans = []
    cursor = 0
    for page, body in enumerate(bodies, 1):
        spans.append(PageSpan(page, cursor, cursor + len(body)))
        cursor += len(body) + 2
    pages = physical_pages(original, spans, 3)
    result = process_global_output(
        _output([_finding("RIESGO", quotes=[_quote(left + " " + right, 1)])]),
        playbook=parse_review_profile(None), source=original, pages=pages, revision_id=_REVISION,
        original=ReviewEvidenceContext(original, pages, [], lambda start, end: (start, end)),
    )
    ref = result.findings.findings[0]["source_refs"][0]
    assert ref["evidence_status"] == "VERIFIED_ORIGINAL_PAGE" and ref["analysis_span"] is None
    assert ref["actual_pages"] == [1, 2]
    assert [pages.text[span["page"] - 1][span["start"]:span["end"]] for span in ref["original_spans"]] == [
        left, right,
    ]


def _run_double():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    ledger = FakeLedger()
    ledger.authority = SimpleNamespace(tenant_id=uuid4(), document_id=uuid4(), revision_id=uuid4())
    ledger.per_call_cap_usd = Decimal(".25")
    ledger.source_sha = sha256(_SOURCE.encode()).hexdigest()
    ledger.create_global_run = AsyncMock(return_value=uuid4())
    ledger._context = AsyncMock()
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    tx = session.begin.return_value
    tx.__aenter__ = AsyncMock(return_value=tx)
    tx.__aexit__ = AsyncMock(return_value=False)
    ledger.sessions = lambda: session
    return ledger


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["missing_spans", "invalid_span", "cardinality"])
async def test_provenance_failure_rejects_only_one_finding_after_paid_response(monkeypatch, broken):
    from src.analysis.application import n4_global_review as motor
    from src.core.ai.review.verification import FindingVerification, QuoteSpan, QuoteVerification

    verifier = motor.verify_finding

    def verify(quotes, *args, **kwargs):
        if quotes[0].text == "Synthetic broken evidence":
            spans = () if broken == "missing_spans" else (QuoteSpan(1, 0, len(_SOURCE) + 1),)
            quote = QuoteVerification("VERIFIED_EXACT", 1, 1, (1,), 0, len(_SOURCE) + 1, spans)
            return FindingVerification("VERIFIED", () if broken == "cardinality" else (quote,), ())
        return verifier(quotes, *args, **kwargs)

    monkeypatch.setattr(motor, "verify_finding", verify)
    monkeypatch.setattr(motor, "progress", AsyncMock(return_value={
        "examined_windows": 1, "total_windows": 1, "status": "COMPLETE",
    }))
    monkeypatch.setattr(motor, "window_statuses", AsyncMock(return_value={0: "EXAMINED"}))

    provider = SimulatedProvider()
    output = _output([
        _finding("RIESGO", quotes=[_quote(_P1, 1)]),
        _finding("RIESGO", quotes=[_quote("Synthetic broken evidence", 1)]),
        _finding("RIESGO", quotes=[_quote(_P2, 2)]),
    ])
    provider.review = AsyncMock(return_value=ReviewResult(output, ReviewReceipt(
        "openai", provider.route.model, 40, 10, provider.route.charge(40, 10), "stop", 1,
    )))
    ledger = _run_double()
    pages = physical_pages(_SOURCE, _SPANS, 2)
    result = await motor.run_global_review(
        ledger=ledger, provider=provider, settings=_settings(), playbook=parse_review_profile(None),
        project_id=uuid4(), source=_SOURCE, pages=pages,
        original=ReviewEvidenceContext(_SOURCE, pages, [], lambda start, end: (start, end)),
        run_cap=Decimal("1"), call_cap=ledger.per_call_cap_usd,
    )
    assert result.outcome.status == "COMPLETE" and result.outcome.persisted_result_windows == 1
    assert result.diagnostics.accepted == 2
    assert result.diagnostics.rejected == {"VERIFICATION_PROVENANCE_INCONSISTENT": 1}
    provider.review.assert_awaited_once()
    assert ledger.charges == ledger.holds == 1
    record = next(iter(ledger.records.values()))
    assert record.status == "SETTLED"
    assert {item["claim"]["source_quote"] for item in record.findings.findings} == {_P1, _P2}


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["original_text", "page_count", "page_identity", "offsets"])
async def test_document_invariants_block_before_creating_run_or_counting_tokens(monkeypatch, broken):
    from src.analysis.application import n4_global_review as motor

    pages = physical_pages(_SOURCE, _SPANS, 2)
    original_text, original_pages = _SOURCE, pages
    def mapper(start, end):
        if broken == "offsets" and start == 0 and end == len(_P1):
            return start + 1, end + 1
        return start, end

    if broken == "original_text":
        original_text = _SOURCE + " synthetic difference"
    elif broken == "page_count":
        original_pages = physical_pages(_SOURCE, _SPANS, 3)
    elif broken == "page_identity":
        original_pages = motor.PhysicalPages(tuple(reversed(pages.text)), pages.spans)

    provider = SimulatedProvider()
    monkeypatch.setattr(provider, "count_tokens", AsyncMock())
    monkeypatch.setattr(provider, "review", AsyncMock())
    ledger = _run_double()
    with pytest.raises(GlobalReviewBlocked):
        await motor.run_global_review(
            ledger=ledger, provider=provider, settings=_settings(), playbook=parse_review_profile(None),
            project_id=uuid4(), source=_SOURCE, pages=pages,
            original=ReviewEvidenceContext(original_text, original_pages, [], mapper),
            run_cap=Decimal("1"), call_cap=ledger.per_call_cap_usd,
        )
    ledger.create_global_run.assert_not_awaited()
    provider.count_tokens.assert_not_awaited()
    provider.review.assert_not_awaited()
    assert ledger.holds == ledger.charges == 0


def _coverage_output(findings, statuses):
    base = _output(findings)
    return ReviewGlobalOutput.model_validate({
        **base.model_dump(),
        "control_coverage": [
            {"epc_control_id": cid, "status": statuses.get(cid, "NO_APLICA"),
             "clause_refs": [], "note": "Synthetic"}
            for cid in EPC_CONTROL_DIMENSIONS
        ],
    })


@pytest.mark.parametrize("kind", ["RIESGO", "INCOHERENCIA"])
@pytest.mark.parametrize("severity", ["CRITICA", "ALTA", "MEDIA", "BAJA"])
def test_control_with_risk_or_incoherence_finding_is_never_conforme(kind, severity):
    quotes = [_quote(_P1, 1), _quote(_P2, 2)]
    out = _coverage_output(
        [_finding(kind, quotes=quotes, control="EPC-02", severity=severity)],
        {"EPC-02": "CONFORME", "EPC-03": "CONFORME", "EPC-04": "AUSENTE"},
    )
    rows = dict(_process(out).diagnostics.control_coverage)
    assert rows["EPC-02"] == "CON_RIESGO"
    assert rows["EPC-03"] == "CONFORME"  # no finding: untouched
    assert rows["EPC-04"] == "AUSENTE" and rows["EPC-05"] == "NO_APLICA"


def test_rejected_finding_does_not_force_con_riesgo():
    out = _coverage_output(
        [_finding("RIESGO", quotes=[], control="EPC-02", severity="MEDIA")],
        {"EPC-02": "CONFORME"},
    )
    processed = _process(out)
    assert processed.diagnostics.accepted == 0
    assert dict(processed.diagnostics.control_coverage)["EPC-02"] == "CONFORME"


def test_enforce_risk_states_covers_directed_checkpoint_rows():
    from src.analysis.application.n4_directed_coverage import enforce_risk_states

    items = [
        {"claim": {"finding_type": "RIESGO", "epc_control_id": "EPC-02"}},
        {"claim": {"finding_type": "AUSENCIA", "epc_control_id": "EPC-03"}},
    ]
    rows = [["EPC-02", "CONFORME"], ["EPC-03", "CONFORME"], ["EPC-04", "NOT_EXAMINED"]]
    assert enforce_risk_states(rows, items) == [
        ("EPC-02", "CON_RIESGO"), ("EPC-03", "CONFORME"), ("EPC-04", "NOT_EXAMINED"),
    ]
