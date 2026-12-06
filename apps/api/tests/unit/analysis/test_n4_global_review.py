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
        "findings": findings,
        "control_coverage": [
            {"epc_control_id": cid, "status": "NO_APLICA", "clause_refs": [], "note": "Synthetic"}
            for cid in EPC_CONTROL_DIMENSIONS
        ] if coverage else [],
        "outstanding_references": ["Synthetic annex"],
    })


def _process(output):
    return process_global_output(
        output, playbook=parse_review_profile(None), source=_SOURCE,
        pages=physical_pages(_SOURCE, _SPANS, 2), revision_id=_REVISION,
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
    assert risk["cross_check_status"] is None and risk["epc_control_id"] == "EPC-02"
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
    assert result.diagnostics.accepted == 1
    assert result.diagnostics.rejected == {
        "RIESGO_WITHOUT_QUOTE": 1, "QUOTE_NOT_FOUND_ON_PAGE": 2,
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
                  "supporting_quotes", "sections_reviewed"):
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
