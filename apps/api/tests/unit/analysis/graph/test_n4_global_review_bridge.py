"""WP3 opt-in bridge and frozen artifact checks using synthetic inputs."""
from decimal import Decimal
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


def test_global_proposals_survive_artifact_without_promoting_severity():
    result = _process(_output([
        _finding("RIESGO", quotes=[_quote(_P1, 1)], severity="ALTA"),
        _finding("INCOHERENCIA", quotes=[_quote(_P1, 1), _quote(_P2, 2)], control="EPC-04"),
        _finding("AUSENCIA", control="EPC-05", sections=["Synthetic section"]),
    ]))
    risks = [
        bridge._candidate_payload(
            f["claim"], f["source_refs"], _SOURCE, revision_id=_REVISION,
            page_spans=_SPANS, map_claimed=True,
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
