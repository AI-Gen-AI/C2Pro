"""WP3 opt-in bridge and frozen artifact checks using synthetic inputs."""
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.adapters.graph import n4_governed_bridge as bridge
from src.analysis.adapters.graph.document_artifact_builder import build_document_artifact
from tests.unit.analysis.test_n4_global_review import (
    _P1,
    _P2,
    _REVISION,
    _SOURCE,
    _SPANS,
    _finding,
    _output,
    _process,
    _quote,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", [None, "review_global_v1 ", "legacy", "review_global_v1"])
async def test_selector_is_exact_and_opt_in(monkeypatch, selector):
    if selector is None:
        monkeypatch.delenv("C2PRO_N4_ENGINE", raising=False)
    else:
        monkeypatch.setenv("C2PRO_N4_ENGINE", selector)
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
    monkeypatch.setenv("C2PRO_N4_GRAPH_PRIMARY_PROVIDER", "unsupported")
    monkeypatch.setattr(bridge, "_identity", lambda state: (SimpleNamespace(), uuid4(), _SOURCE))
    monkeypatch.setattr(bridge, "_limits", lambda: (Decimal("1"), Decimal(".25"), 4000, 0))
    run_global = AsyncMock(side_effect=bridge.N4GraphBridgeBlocked("global sentinel"))
    monkeypatch.setattr(bridge, "_run_global_in_graph", run_global)
    with pytest.raises(bridge.N4GraphBridgeBlocked):
        await bridge.run_governed_n4_in_graph({})
    if selector == "review_global_v1":
        run_global.assert_awaited_once()
    else:
        run_global.assert_not_awaited()


@pytest.fixture(autouse=True)
def isolate_disclosure_port(monkeypatch):
    """These tests isolate bridge logic; PostgreSQL/wire tests own admission."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def isolated_admission(_state, _path):
        yield

    monkeypatch.setattr(bridge, "bind_document_egress", isolated_admission)


def test_global_proposals_survive_artifact_without_promoting_severity():
    result = _process(_output([
        _finding("RIESGO", quotes=[_quote(_P1, 1)], severity="ALTA"),
        _finding("INCOHERENCIA", quotes=[_quote(_P1, 1), _quote(_P2, 2)], control="EPC-04"),
        _finding("AUSENCIA", control="EPC-05", sections=["Synthetic section"]),
    ]))
    risks = [
        bridge._candidate_payload(
            f["claim"], f["source_refs"], _SOURCE, revision_id=_REVISION,
            page_spans=_SPANS, map_claimed=True, original_sha=sha256(_SOURCE.encode()).hexdigest(),
        )
        for f in result.findings.findings
    ]
    artifact = build_document_artifact({
        "document_id": "doc-synthetic",
        "document_revision_id": _REVISION,
        "doc_type": "contract",
        "extracted_risks": risks,
    })
    by_type = {risk.finding_type: risk for risk in artifact.extracted_risks}
    assert set(by_type) == {"RIESGO", "INCOHERENCIA", "AUSENCIA"}
    assert all(risk.severity is None for risk in by_type.values())
    assert by_type["RIESGO"].severity_proposed == "HIGH"
    assert by_type["RIESGO"].epc_control_id == "EPC-02"
    assert by_type["INCOHERENCIA"].supporting_quotes == [_P2]
    assert by_type["INCOHERENCIA"].negotiation_ask == "Synthetic change"
    assert by_type["AUSENCIA"].source_quote is None
    assert by_type["AUSENCIA"].source_quote_status == "NOT_FOUND_IN_DOCUMENT"
    assert by_type["AUSENCIA"].sections_reviewed == ["Synthetic section"]


@pytest.mark.asyncio
async def test_global_failure_does_not_log_private_exception_message(monkeypatch, caplog):
    import logging

    secret = "Synthetic private contract clause 123456"
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
    monkeypatch.setattr(bridge, "_identity", lambda state: (SimpleNamespace(), uuid4(), _SOURCE))
    monkeypatch.setattr(bridge, "_limits", lambda: (Decimal("1"), Decimal(".25"), 4000, 0))
    monkeypatch.setattr(bridge, "_run_global_in_graph", AsyncMock(side_effect=RuntimeError(secret)))
    with pytest.raises(bridge.N4GraphBridgeBlocked, match="^global review failed: RuntimeError$") as exc:
        try:
            await bridge.run_governed_n4_in_graph({})
        except bridge.N4GraphBridgeBlocked:
            # Exercise the downstream exception logger, not just str(exc).
            logging.getLogger(__name__).exception("synthetic graph failure")
            raise
    assert exc.value.__suppress_context__
    assert exc.value.__cause__ is None
    assert secret not in caplog.text
    assert "global review failed: RuntimeError" in caplog.text


def test_run_diagnostics_survive_existing_artifact_json_without_legacy_drift():
    from src.analysis.application.n4_global_review import GlobalReviewRun, parse_review_profile
    from src.analysis.application.n4_incremental_runner import N4RunOutcome

    run_id = uuid4()
    processed = _process(_output([_finding("RIESGO", quotes=[_quote(_P1, 1)])]))
    report = GlobalReviewRun(
        N4RunOutcome(run_id, "COMPLETE", 1, 1, settled_receipt_windows=1, persisted_result_windows=1),
        processed.diagnostics, 100, 25, Decimal(".012345"), 17, 0,
    )
    snapshot = report.result_snapshot(playbook=parse_review_profile(None),
                                      source_sha256=sha256(_SOURCE.encode()).hexdigest())
    assert snapshot is not None
    state = {"document_id": "synthetic", "document_revision_id": _REVISION, "doc_type": "contract"}
    legacy = build_document_artifact(state).model_dump(mode="json")
    assert "n4_review_diagnostics" not in legacy
    payload = build_document_artifact({**state, "n4_review_diagnostics": snapshot}).model_dump(mode="json")
    assert payload["n4_review_diagnostics"] == snapshot
    assert {k: v for k, v in payload.items() if k != "n4_review_diagnostics"} == legacy
    assert snapshot["run_id"] == str(run_id)
    assert snapshot["settled_cost_usd"] == "0.012345"
    assert snapshot["input_tokens"] == 100 and snapshot["output_tokens"] == 25
    assert snapshot["latency_ms"] == 17 and snapshot["complete"] is True
    assert len(snapshot["diagnostics"]["control_coverage"]) == 20
    assert snapshot["diagnostics"]["outstanding_references"] == ["Synthetic annex"]


def test_replayed_report_does_not_invent_diagnostics():
    from src.analysis.application.n4_global_review import GlobalReviewRun, parse_review_profile
    from src.analysis.application.n4_incremental_runner import N4RunOutcome

    report = GlobalReviewRun(N4RunOutcome(uuid4(), "COMPLETE", 1, 1), None, None, None, Decimal(0), 0, 0)
    assert report.result_snapshot(playbook=parse_review_profile(None), source_sha256="a" * 64) is None


def test_wp41_original_and_unverified_survive_artifact_and_hitl_without_fake_literals():
    from src.analysis.application.n4_global_review import (
        ReviewEvidenceContext,
        parse_review_profile,
        physical_pages,
        process_global_output,
    )
    from src.documents.domain.quote_page_locator import PageSpan
    from src.modules.hitl.application.review_findings_view import _project

    original = "Synthetic clause. The obliga-\ntion is definitive."
    pages = physical_pages(original, [PageSpan(1, 0, len(original))], 1)
    result = process_global_output(
        _output([
            _finding("RIESGO", quotes=[_quote("The obligation is definitive.", 1)]),
            _finding("RIESGO", quotes=[_quote("Invented unrelated literal", 1)]),
        ]),
        playbook=parse_review_profile(None), source=original, pages=pages, revision_id=_REVISION,
        original=ReviewEvidenceContext(original, pages, [], lambda start, end: (start, end)),
    )
    risks = [
        bridge._candidate_payload(
            f["claim"], f["source_refs"], original, revision_id=_REVISION, page_spans=pages.spans,
            map_claimed=True, original_sha=sha256(original.encode()).hexdigest(),
        )
        for f in result.findings.findings
    ]
    artifact = build_document_artifact({
        "document_id": "doc-synthetic", "document_revision_id": _REVISION,
        "doc_type": "contract", "extracted_risks": risks,
    })
    by_status = {risk.cross_check_status: risk for risk in artifact.extracted_risks}
    verified, missing = by_status["VERIFIED"], by_status["NOT_VERIFIED"]
    assert verified.source_evidence_status == "VERIFIED_ORIGINAL_PAGE"
    assert verified.source_quote_status == "VERIFIED_ORIGINAL_PAGE"
    assert verified.source_quote is None and verified.page_number == 1
    assert verified.page_verification_status == "VERIFIED_ORIGINAL_PAGE"
    assert missing.source_evidence_status == "MISSING_SOURCE_QUOTE"
    assert missing.source_quote is None and missing.page_number is None
    assert verified.severity is None and missing.severity is None
    for item in (verified, missing):
        view = _project(item.model_dump(mode="json"))
        assert view["cross_check_status"] == item.cross_check_status
        assert view["verification_citations"] == item.verification_citations
    bad = result.findings.findings[0]
    with pytest.raises(bridge.N4GraphBridgeBlocked, match="provenance"):
        bridge._candidate_payload(
            bad["claim"], bad["source_refs"], original, revision_id=_REVISION, page_spans=pages.spans,
            original_sha="a" * 64,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["ledger_read", "candidate_read", "candidate_projection"])
@pytest.mark.parametrize("persist_fails", [False, True])
async def test_post_generation_failure_is_safe_in_real_node_and_error_event(monkeypatch, failure, persist_fails):
    from contextlib import asynccontextmanager
    from unittest.mock import MagicMock

    from structlog.testing import capture_logs

    from src.analysis.adapters.graph import nodes
    from src.analysis.application.n4_incremental_runner import N4RunOutcome
    from src.core import database, processing_authority

    secret = "Synthetic private contract clause after paid generation"
    persistence_secret = "Synthetic private SQL parameters in error event"
    tenant, project, document = uuid4(), uuid4(), uuid4()
    authority = SimpleNamespace(tenant_id=tenant, revision_id=uuid4(), document_id=document)
    outcome = N4RunOutcome(uuid4(), "COMPLETE", 1, 1, settled_receipt_windows=1, persisted_result_windows=1)
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
    monkeypatch.setattr(bridge, "_identity", lambda state: (authority, project, _SOURCE))
    monkeypatch.setattr(bridge, "_limits", lambda: (Decimal("1"), Decimal(".25"), 4000, 0))
    monkeypatch.setattr(bridge, "_run_global_in_graph", AsyncMock(return_value=(outcome, _SPANS, True, None)))
    if failure == "ledger_read":
        monkeypatch.setattr(bridge, "_load_run_ledger", AsyncMock(side_effect=RuntimeError(secret)))
    else:
        monkeypatch.setattr(bridge, "_load_run_ledger", AsyncMock(return_value=([], [])))
        monkeypatch.setattr(bridge, "assess_n4_run", lambda **kwargs: {"status": "COMPLETE"})
        read_session = MagicMock()
        read_session.__aenter__ = AsyncMock(return_value=read_session)
        read_session.__aexit__ = AsyncMock(return_value=False)
        tx = read_session.begin.return_value
        tx.__aenter__ = AsyncMock(return_value=tx)
        tx.__aexit__ = AsyncMock(return_value=False)
        if failure == "candidate_read":
            read_session.execute = AsyncMock(side_effect=[MagicMock(), RuntimeError(secret)])
        else:
            rows, unresolved = MagicMock(), MagicMock()
            rows.mappings.return_value.all.return_value = [{"claim": {}, "source_refs": []}]
            unresolved.scalars.return_value.all.return_value = []
            read_session.execute = AsyncMock(side_effect=[MagicMock(), rows, unresolved])
            monkeypatch.setattr(bridge, "_candidate_payload", MagicMock(side_effect=RuntimeError(secret)))
        monkeypatch.setattr(bridge, "get_session_factory", lambda: lambda: read_session)

    event_session = MagicMock()
    event_session.flush = AsyncMock(side_effect=RuntimeError(persistence_secret) if persist_fails else None)

    @asynccontextmanager
    async def session_with_tenant(requested_tenant):
        assert requested_tenant == tenant
        yield event_session

    monkeypatch.setattr(database, "get_session_with_tenant", session_with_tenant)
    monkeypatch.setattr(processing_authority, "fence_current", AsyncMock())
    state = {"tenant_id": str(tenant), "project_id": str(project), "document_id": str(document),
             "document_text": _SOURCE, "messages": []}
    with capture_logs() as logs:
        result = await nodes.risk_extractor_node(state)
    assert result["workflow_terminated"] is True
    assert result["extracted_risks"] == []
    record = result["node_results"][-1].error
    assert record.message == "global review failed: RuntimeError"
    assert record.error_type == "N4GraphBridgeBlocked"
    event = event_session.add.call_args.args[0]
    assert event.event_type == "processing_error"
    assert event.payload_trace["node_result"]["error"]["message"] == record.message
    for private in (secret, persistence_secret):
        assert private not in str(event.payload_trace)
        assert private not in str(logs)
        assert private not in result["critique_notes"]
    event_session.flush.assert_awaited_once()
    if persist_fails:
        persist_log = next(row for row in logs if row["event"] == "node_error_persist_failed")
        assert persist_log["error_type"] == "RuntimeError"
        assert "error" not in persist_log and "exc_info" not in persist_log
