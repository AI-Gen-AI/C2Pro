import json
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.config import settings
from src.core.privacy.anonymizer import PiiAnonymizerService, RequiredPrivacyTierUnavailable
from src.wbs.adapters.ai import live_gateway
from src.wbs.intelligence.reviewer.model_port import LiveModelExecutionBlocked
from src.wbs.proposals.contracts import ProposalRejected
from src.wbs.proposals.model import ModelProposalProvider
from tests.modules.wbs.test_adr037_proposal_provider import _context, _row

pytestmark = pytest.mark.asyncio


class Analyzer:
    def analyze(self, *, text, **_kwargs):
        name = "Persona Caso Sintético"
        if name not in text:
            return []
        start = text.index(name)
        return [SimpleNamespace(start=start, end=start + len(name), entity_type="PERSON")]


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "wbs_live_model_enabled", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "unused-synthetic-test-value")
    monkeypatch.setattr(PiiAnonymizerService, "_get_analyzer", lambda *_: Analyzer())


async def test_model_boundary_runs_real_n2_before_any_outbound_data(monkeypatch, enabled):
    context = _context(_row("schedule", "Secret sheet!1", "Montaje Persona Caso Sintético"),
                       _row("budget", "Secret sheet!2", "Obra demo@example.invalid"))
    ledger = []
    calls = []
    output = '{"nodes":[{"ref":"n1","name":"Montaje","work_package":true,"rationale":"Montaje de obra","evidence":[{"ref":1,"quote":"Montaje"},{"ref":2,"quote":"Obra"}]}]}'

    async def escrow(**kwargs):
        ledger.append(kwargs)
        return await kwargs["invoke"](str(uuid4()))

    class Transport:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
            self.messages = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def create(self, **kwargs):
            assert ledger and "tools" not in kwargs
            calls.append(kwargs)
            return SimpleNamespace(model=kwargs["model"], stop_reason="end_turn", usage=SimpleNamespace(
                input_tokens=64, output_tokens=32), content=[SimpleNamespace(type="text", text=output)])

    monkeypatch.setattr(live_gateway, "execute_budgeted_legacy_call", escrow)
    monkeypatch.setattr(live_gateway, "AsyncAnthropic", Transport)
    result = await ModelProposalProvider(uuid4()).propose(context)
    body = calls[0]["messages"][0]["content"]
    assert len(calls) == 1 and result.provider == "model"
    assert "[REDACTED]" in body and "[PERSON_001]" in body
    assert "Persona Caso Sintético" not in body and "demo@example.invalid" not in body
    assert "Secret sheet" not in body and str(context.project_id) not in body
    assert ledger[0]["source"] == f"wbs:initial:{context.project_id}" and ledger[0]["max_charge_usd"] > 0
    assert set(result.nodes[0].origins) == {row.origin for row in context.rows}


async def test_runtime_ner_failure_stops_before_booking_budget_or_calling_model(monkeypatch, enabled):
    class BrokenAnalyzer:
        def analyze(self, **_kwargs):
            raise RuntimeError("synthetic analyzer failure")

    monkeypatch.setattr(PiiAnonymizerService, "_get_analyzer", lambda *_: BrokenAnalyzer())
    def forbidden(*_args, **_kwargs):
        raise AssertionError("no side effects after a failed privacy scan")
    monkeypatch.setattr(live_gateway, "execute_budgeted_legacy_call", forbidden)
    monkeypatch.setattr(live_gateway, "AsyncAnthropic", forbidden)
    context = _context(_row("schedule", "S1", "Datos privados"), _row("budget", "B1", "Prueba"))
    with pytest.raises(RequiredPrivacyTierUnavailable):
        await ModelProposalProvider(uuid4()).propose(context)


async def test_feature_off_cannot_construct_live_gateway(monkeypatch):
    monkeypatch.setattr(settings, "wbs_live_model_enabled", False)
    with pytest.raises(LiveModelExecutionBlocked):
        live_gateway.WBSLiveGateway()


@pytest.mark.parametrize("response", [
    '{"nodes":[{"ref":"n1","name":"Nodo","work_package":true,"rationale":"Prueba","evidence":[{"ref":3,"quote":"Datos"}]}]}',
    '{"approve":true,"nodes":[]}',
    '{"nodes":[{"ref":"n1","parent_ref":"n2","name":"Nodo","work_package":true,"rationale":"Prueba","evidence":[{"ref":1,"quote":"Datos"}]}]}',
])
async def test_unvalidated_model_output_cannot_create_a_proposal(response):
    class Gateway:
        async def call(self, **_kwargs):
            return live_gateway.BilledResponse(response, "synthetic", 100, 100, Decimal("0.01"), True)
    context = _context(_row("schedule", "S1", "Datos"), _row("budget", "B1", "Prueba"))
    with pytest.raises(ProposalRejected, match="MODEL_INVALID"):
        await ModelProposalProvider(uuid4(), Gateway()).propose(context)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_reference", [None, "neighbor", "unrelated"])
async def test_each_model_node_cites_its_own_schedule_scope(bad_reference):
    schedule = (
        _row("schedule", "Cronograma!B2", "Obra y montaje"),
        _row("schedule", "Cronograma!B3", "Montaje de estructura"),
        _row("schedule", "Cronograma!B4", "Ensayo de carga"),
    )
    budget = _row("budget", "Presupuesto!C4", "Montaje de estructura")
    context = _context(*schedule, budget)
    nodes = [
        {"ref": "n1", "name": "Obra y montaje", "work_package": False, "rationale": "Obra agrupada",
         "evidence": [{"ref": 1, "quote": "Obra y montaje"}]},
        {"ref": "n2", "parent_ref": "n1", "name": "Montaje de estructura", "work_package": True,
         "rationale": "Montaje de estructura presupuestado", "evidence": [
            {"ref": 2, "quote": "Montaje de estructura"}, {"ref": 4, "quote": "Montaje de estructura"}]},
        {"ref": "n3", "parent_ref": "n1", "name": "Ensayo de carga", "work_package": True,
         "rationale": "Ensayo del cronograma", "evidence": [{"ref": 3, "quote": "Ensayo de carga"}]},
    ]
    if bad_reference == "neighbor":
        nodes[2]["evidence"] = [{"ref": 2, "quote": "Ensayo de carga"}]
    elif bad_reference == "unrelated":
        nodes[2]["evidence"] = [{"ref": 2, "quote": "Montaje de estructura"}]

    class Gateway:
        async def call(self, **_kwargs):
            return live_gateway.BilledResponse(json.dumps({"nodes": nodes}), "synthetic", 100, 100, Decimal("0.01"), True)

    provider = ModelProposalProvider(uuid4(), Gateway())  # type: ignore[arg-type]
    if bad_reference:
        with pytest.raises(ProposalRejected, match="MODEL_INVALID"):
            await provider.propose(context)
    else:
        proposal = await provider.propose(context)
        assert [(node.name, tuple(origin for origin in node.origins if origin.family == "schedule"))
                for node in proposal.nodes] == [(row.label, (row.origin,)) for row in schedule]
