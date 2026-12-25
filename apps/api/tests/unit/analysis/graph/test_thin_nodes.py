# ruff: noqa: S101
"""Thin-node delegation tests for the decoupled LangGraph nodes.

These tests prove that:
  * Each node only reads/writes state and delegates to a use case.
  * The node does not contain inline AI prompts or business math.

Dependency injection is performed via `monkeypatch` on
`src.analysis.adapters.graph.dependencies.get_ai_service` so no real
Anthropic wrapper is constructed.

Refers to EPIC-CORE-DECOUPLE / TASK-IMPL-010 Phase 3 coverage gate.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest

from src.analysis.adapters.graph.schema import ProjectState
from src.analysis.domain.node_result import NodeResult, NodeStatus
from src.modules.hitl.domain.entities import ReviewStatus

_ASYNC_CONTEXT_DEFAULT = object()


class _FakeAI:
    def __init__(self, payload: Any | None = None, raises: Exception | None = None) -> None:
        self._payload = payload
        self._raises = raises
        self.calls: list[tuple[str, str]] = []

    async def run_extraction(self, system_prompt: str, user_content: str) -> Any:
        await asyncio.sleep(0)
        self.calls.append((system_prompt, user_content))
        if self._raises:
            raise self._raises
        return self._payload


def _make_state(**overrides) -> ProjectState:
    defaults: dict = {
        "project_id": "00000000-0000-0000-0000-000000000001",
        "document_id": "00000000-0000-0000-0000-000000000002",
        "document_text": "sample",
        "doc_type": "",
        "messages": [],
        "extracted_risks": [],
        "extracted_wbs": [],
        "confidence_score": 0.0,
        "critique_notes": "",
        "human_feedback": "",
        "retry_count": 0,
        "tenant_id": "00000000-0000-0000-0000-000000000099",
        "analysis_id": None,
        "human_approval_required": False,
        "document_parsed": False,
        "document_category": "",
        "anonymized_text": "",
        "pii_redactions": [],
        "extracted_stakeholders": [],
        "raci_matrix": [],
        "coherence_score": 0,
        "coherence_breakdown": {},
        "bom_items": [],
        "knowledge_graph_nodes": [],
        "knowledge_graph_edges": [],
        "decision_package": {},
        "citations": [],
        "citation_validation_passed": False,
        "final_report": {},
    }
    defaults.update(overrides)
    return defaults  # type: ignore[return-value]


class _AsyncContext:
    def __init__(self, value: Any = _ASYNC_CONTEXT_DEFAULT) -> None:
        self.value = value

    async def __aenter__(self) -> Any:
        return self.value

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeHitlService:
    def __init__(self, status: ReviewStatus) -> None:
        self.status = status
        self.calls: list[dict[str, Any]] = []

    async def route_for_review(self, **kwargs: Any) -> ReviewStatus:
        await asyncio.sleep(0)
        self.calls.append(kwargs)
        return self.status


# ── N3 router_node ──────────────────────────────────────────────────────────


class TestRouterNodeThinDelegation:
    @pytest.mark.asyncio
    async def test_empty_text_routes_to_insufficient_extractable_text(self, monkeypatch) -> None:
        """Test Suite ID: TS-HOTFIX-ANALYSIS-NO-TEXT-001."""
        from src.analysis.adapters.graph import nodes

        def _explode(*_a, **_kw):
            raise AssertionError("get_ai_service called for empty text")

        monkeypatch.setattr(nodes, "get_ai_service", _explode, raising=False)

        result = await nodes.router_node(_make_state(document_text=" \n\t "))

        assert result["doc_type"] == "insufficient_extractable_text"
        assert result["node_results"][-1].status is NodeStatus.SKIPPED
        assert any(
            "No extractable text" in message.content
            and "OCR required" in message.content
            for message in result["messages"]
        )

    @pytest.mark.asyncio
    async def test_uses_existing_doc_type_when_valid(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        # get_ai_service must not even be constructed for the short-circuit path.
        def _explode(*_a, **_kw):
            raise AssertionError("get_ai_service called on short-circuit path")
        monkeypatch.setattr(nodes, "get_ai_service", _explode, raising=False)

        state = _make_state(doc_type="contract")
        msg_count_before = len(state["messages"])
        result = await nodes.router_node(state)
        assert result["doc_type"] == "contract"
        assert result["node_results"][-1].status is NodeStatus.OK
        # Parity with original: short-circuit adds no new message.
        assert len(result["messages"]) == msg_count_before

    @pytest.mark.asyncio
    async def test_delegates_to_use_case_when_unknown(self, monkeypatch) -> None:
        from contextlib import asynccontextmanager

        from src.analysis.adapters.graph import nodes

        @asynccontextmanager
        async def isolated_admission(_state, _path):
            yield

        monkeypatch.setattr(nodes, "bind_document_egress", isolated_admission)

        ai = _FakeAI(payload={"doc_type": "budget"})
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)

        result = await nodes.router_node(_make_state(document_text="capex totals"))
        assert result["doc_type"] == "budget"
        assert len(ai.calls) == 1

    @pytest.mark.asyncio
    async def test_model_failure_must_not_guess_contract_by_keywords(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        ai = _FakeAI(raises=RuntimeError())
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)

        result = await nodes.router_node(_make_state(document_text="contract clauses"))
        assert result["doc_type"] == "classification_unassessed"
        assert result["node_results"][-1].status is NodeStatus.DEGRADED
        assert result["node_results"][-1].degradation_reason == "classification_unassessed"


# ── N12 critique_node ───────────────────────────────────────────────────────


class TestCritiqueNodeThinDelegation:
    @pytest.mark.asyncio
    async def test_ok_from_unverified_revision_must_not_bypass_hitl(self, monkeypatch) -> None:
        """N12 cannot treat a short, unproven upstream excerpt as full coverage."""
        from src.analysis.adapters.graph import nodes
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        ai = _FakeAI(payload={"status": "OK", "notes": ""})
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)

        result = await nodes.critique_node(
            _make_state(extracted_risks=[{"confidence": 0.9}])
        )
        assert result["human_approval_required"] is True
        assert result["confidence_score"] is None
        assert "upstream document completeness not verified" in result["critique_notes"]
        assert _next_after_critique_v2(result) == "human_interrupt"
        assert result["retry_count"] == 0
        node_result = result["node_results"][-1]
        assert node_result.node == "critique"
        assert node_result.status is NodeStatus.OK

    @pytest.mark.asyncio
    async def test_unsupported_retry_requires_hitl_without_reextraction(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        ai = _FakeAI(payload={
            "status": "RETRY",
            "notes": "redo",
            "findings": [],
        })
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)

        result = await nodes.critique_node(
            _make_state(
                document_text="EPC-04: The Contractor shall rectify a notified defect within 14 days.",
                extracted_risks=[{"confidence": 0.9}],
                retry_count=0,
            )
        )
        assert result["confidence_score"] is None
        assert result["retry_count"] == 0
        assert result["human_approval_required"] is True
        assert result["critique_notes"].startswith("N12_UNASSESSED:")
        assert _next_after_critique_v2(result) == "human_interrupt"

    @pytest.mark.asyncio
    async def test_llm_cited_finding_cannot_auto_reextract_without_semantic_proof(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        quote = "The Contractor shall rectify a notified defect within 14 days."
        ai = _FakeAI(payload={
            "status": "RETRY",
            "notes": "Missing defects obligation.",
            "findings": [{
                "clause_ref": "EPC-04",
                "issue_type": "omission",
                "source_quote": quote,
                "explanation": "The defects obligation was omitted.",
            }],
        })
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)

        result = await nodes.critique_node(
            _make_state(
                document_text=f"EPC-04: {quote}",
                doc_type="contract",
                extracted_risks=[{"confidence": 0.9}],
                retry_count=0,
            )
        )
        assert result["confidence_score"] is None
        assert result["retry_count"] == 0
        assert result["human_approval_required"] is True
        assert "EPC-04" in result["critique_notes"]
        assert _next_after_critique_v2(result) == "human_interrupt"

    @pytest.mark.asyncio
    async def test_use_case_exception_emits_failed_node_result_and_persists_error(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N12 use-case failures are observable NodeResult failures."""
        from src.analysis.adapters.graph import nodes

        persisted: list[NodeResult] = []

        class _FailingCritiqueUseCase:
            def __init__(self, ai: Any) -> None:
                self.ai = ai

            async def execute(self, _command: Any) -> Any:
                raise RuntimeError("critique service unavailable")

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.setattr(
            nodes,
            "CritiqueExtractionUseCase",
            _FailingCritiqueUseCase,
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "_persist_node_error",
            lambda state, result: persisted.append(result),
            raising=False,
        )

        result = await nodes.critique_node(
            _make_state(extracted_risks=[], confidence_score=0.99)
        )

        assert result["confidence_score"] is None
        node_result = result["node_results"][-1]
        assert node_result.node == "critique"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert node_result.error.message == "critique service unavailable"
        assert persisted == [node_result]
        assert result["human_approval_required"] is True

    @pytest.mark.asyncio
    async def test_mock_mode_short_circuits(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        # AIService must NOT be touched in mock mode
        def _explode(*_a, **_kw):
            raise AssertionError("get_ai_service called in mock mode")
        monkeypatch.setattr(nodes, "get_ai_service", _explode, raising=False)

        result = await nodes.critique_node(_make_state(confidence_score=0.99))
        assert result["confidence_score"] is None
        assert result["human_approval_required"] is True
        node_result = result["node_results"][-1]
        assert node_result.node == "critique"
        assert node_result.confidence is None
        assert node_result.data["human_approval_required"] is True


# ── N4/N5 deterministic helper shims ────────────────────────────────────────


class TestDeterministicShims:
    def test_deterministic_contract_risks(self) -> None:
        from src.analysis.adapters.graph import nodes

        risks = nodes._deterministic_contract_risks("penalty 2% for delay")
        assert risks and risks[0]["category"] == "LEGAL"

    def test_deterministic_contract_risks_spanish_terms(self) -> None:
        """TS-QA-SWAGGER-ANALYSIS-001 deterministic fallback must cover Spanish contracts."""
        from src.analysis.adapters.graph import nodes

        risks = nodes._deterministic_contract_risks(
            "Penalización por retraso. Pago dentro de 30 días. Garantía de 24 meses."
        )

        assert {"LEGAL", "BUDGET", "QUALITY"}.issubset(
            {risk["category"] for risk in risks}
        )

    def test_deterministic_contract_risks_use_verbatim_source_sentences(self) -> None:
        """TS-QA-SWAGGER-ANALYSIS-001 deterministic fallback must use source-grounded quotes."""
        from src.analysis.adapters.graph import nodes

        risks = nodes._deterministic_contract_risks(
            "Clause 5.1: Payment shall be made within 30 days after certified milestones. "
            "Clause 8.2: Warranty period is 24 months after handover."
        )
        by_category = {risk["category"]: risk for risk in risks}

        budget_quote = by_category["BUDGET"]["source_quote"]
        assert budget_quote.startswith(
            "Clause 5.1: Payment shall be made within 30 days after certified milestones."
        )
        assert "Payment shall be made within 30 days" in budget_quote
        assert (
            by_category["BUDGET"]["source_text_snippet"]
            == by_category["BUDGET"]["source_quote"]
        )
        quality_quote = by_category["QUALITY"]["source_quote"]
        assert "Clause 8.2: Warranty period is 24 months after handover." in quality_quote

    def test_deterministic_wbs_items(self) -> None:
        from src.analysis.adapters.graph import nodes

        items = nodes._deterministic_wbs_items("scope with deadline")
        assert {i["code"] for i in items} == {"1.1", "1.2"}

    @pytest.mark.asyncio
    async def test_classify_doc_type_shim(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        ai = _FakeAI(payload={"doc_type": "schedule"})
        monkeypatch.setattr(nodes, "get_ai_service", lambda tenant_id: ai, raising=False)
        assert await nodes._classify_doc_type("text", "tenant") == "schedule"


# ── N4 mock branch ──────────────────────────────────────────────────────────


class TestRiskExtractorMockBranch:
    @pytest.mark.asyncio
    async def test_mock_mode_returns_honest_empty_risks(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        result = await nodes.risk_extractor_node(
            _make_state(document_text="penalty for delay")
        )
        assert result["extracted_risks"] == []

    @pytest.mark.asyncio
    async def test_mock_mode_does_not_fabricate_risks(self, monkeypatch) -> None:
        """Test Suite ID: TS-HOTFIX-ANALYSIS-HONEST-RISK-001."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        result = await nodes.risk_extractor_node(
            _make_state(document_text="penalty for delay", confidence_score=0.2)
        )

        assert result["extracted_risks"] == []
        # No risk was measured: a prior value must not pose as this extraction's confidence.
        assert result["confidence_score"] is None
        assert any(
            "mock mode" in message.content.lower()
            and "no risks extracted" in message.content.lower()
            for message in result["messages"]
        )


class TestWbsExtractorMockBranch:
    @pytest.mark.asyncio
    async def test_mock_mode_uses_deterministic_rules(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        result = await nodes.wbs_extractor_node(
            _make_state(document_text="scope with deadline")
        )
        assert len(result["extracted_wbs"]) == 2


class TestHumanInterruptNode:
    @pytest.mark.asyncio
    async def test_auto_approved_hitl_status_continues_without_langgraph_interrupt(
        self, monkeypatch
    ) -> None:
        """Test Suite ID: TS-QA-SWAGGER-ANALYSIS-002."""
        from src.analysis.adapters.graph import nodes

        service = _FakeHitlService(ReviewStatus.APPROVED)
        monkeypatch.setattr(
            nodes,
            "get_session_with_tenant",
            lambda tenant_id: _AsyncContext(value={"tenant_id": tenant_id}),
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "get_hitl_service_for_graph",
            lambda *, session, tenant_id: service,
            raising=False,
        )

        def _interrupt_must_not_be_called(payload: dict[str, Any]) -> None:
            raise AssertionError(f"unexpected interrupt: {payload}")

        monkeypatch.setattr(nodes, "interrupt", _interrupt_must_not_be_called)

        result = await nodes.human_interrupt_node(
            _make_state(
                doc_type="contract",
                confidence_score=0.9,
                retry_count=2,
                thread_id="thread-swagger-analysis",
            )
        )

        assert result["human_approval_required"] is False
        assert service.calls[0]["item_id"] == UUID(result["document_id"])
        assert service.calls[0]["item_data"]["thread_id"] == "thread-swagger-analysis"
        assert service.calls[0]["metadata"]["thread_id"] == "thread-swagger-analysis"

    @pytest.mark.asyncio
    async def test_explicit_human_requirement_forces_high_impact_even_at_high_confidence(
        self, monkeypatch
    ) -> None:
        """#792: a graph-level human requirement must never auto-approve by confidence."""
        from src.analysis.adapters.graph import nodes
        from src.modules.hitl.domain.entities import ImpactLevel

        service = _FakeHitlService(ReviewStatus.PENDING_REVIEW_REQUIRED)
        monkeypatch.setattr(
            nodes,
            "get_session_with_tenant",
            lambda tenant_id: _AsyncContext(value={"tenant_id": tenant_id}),
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "get_hitl_service_for_graph",
            lambda *, session, tenant_id: service,
            raising=False,
        )

        class InterruptReached(RuntimeError):
            pass

        def _interrupt(payload: dict[str, Any]) -> None:
            assert payload["reason"] == "approval_required"
            raise InterruptReached()

        monkeypatch.setattr(nodes, "interrupt", _interrupt)

        with pytest.raises(InterruptReached):
            await nodes.human_interrupt_node(
                _make_state(
                    doc_type="contract",
                    confidence_score=0.9,
                    retry_count=2,
                    human_approval_required=True,
                    thread_id="thread-required-review",
                )
            )

        assert service.calls[0]["confidence"] == pytest.approx(0.9)
        assert service.calls[0]["impact_level"] is ImpactLevel.HIGH

    @pytest.mark.asyncio
    async def test_review_row_receives_exact_candidate_binding(
        self, monkeypatch
    ) -> None:
        """#714: the review must bind the exact immutable candidate envelope."""
        from src.analysis.adapters.graph import nodes

        service = _FakeHitlService(ReviewStatus.APPROVED)
        monkeypatch.setattr(
            nodes,
            "get_session_with_tenant",
            lambda tenant_id: _AsyncContext(value={"tenant_id": tenant_id}),
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "get_hitl_service_for_graph",
            lambda *, session, tenant_id: service,
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "interrupt",
            lambda payload: (_ for _ in ()).throw(
                AssertionError(f"unexpected interrupt: {payload}")
            ),
        )

        binding = {
            "artifact_id": str(uuid4()),
            "artifact_version": 4,
            "artifact_hash": "a" * 64,
        }
        await nodes.human_interrupt_node(
            _make_state(
                doc_type="contract",
                confidence_score=0.9,
                candidate_binding=binding,
            )
        )

        assert service.calls[0]["item_data"]["candidate_binding"] == binding
        assert service.calls[0]["metadata"]["candidate_binding"] == binding

    @pytest.mark.asyncio
    async def test_hitl_routing_failure_degrades_and_still_interrupts(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N13/N14 HITL routing fails open with DEGRADED and still interrupts."""
        from src.analysis.adapters.graph import nodes

        class InterruptCalled(RuntimeError):
            pass

        def _interrupt(payload: dict[str, Any]) -> None:
            assert payload["reason"] == "approval_required"
            raise InterruptCalled("interrupt called")

        def _failing_session(_tenant_id: UUID) -> _AsyncContext:
            raise RuntimeError("hitl store unavailable")

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.setattr(nodes, "get_session_with_tenant", _failing_session, raising=False)
        monkeypatch.setattr(nodes, "interrupt", _interrupt)

        state = _make_state(doc_type="contract", confidence_score=0.4, retry_count=1)

        with pytest.raises(InterruptCalled):
            await nodes.human_interrupt_node(state)

        node_result = state["node_results"][-1]
        assert node_result.node == "human_interrupt"
        assert node_result.status is NodeStatus.DEGRADED
        assert node_result.degradation_reason == "hitl_routing_failed"


# ── N7 raci_generator_node ──────────────────────────────────────────────────


class TestRaciGeneratorNodeDelegation:
    @pytest.mark.asyncio
    async def test_delegates_to_use_case(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes_extended

        ai = _FakeAI(payload=[{"task": "T1", "role": "R"}])
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )

        result = await nodes_extended.raci_generator_node(
            _make_state(
                extracted_stakeholders=[{"name": "A"}],
                extracted_wbs=[{"code": "1.1"}],
            )
        )
        assert result["raci_matrix"] == [{"task": "T1", "role": "R"}]
        assert len(ai.calls) == 1
        node_result = result["node_results"][-1]
        assert node_result.node == "raci_generator"
        assert node_result.status is NodeStatus.OK
        assert node_result.data == [{"task": "T1", "role": "R"}]

    @pytest.mark.asyncio
    async def test_ai_failure_returns_failed_node_result(self, monkeypatch) -> None:
        """TS-ADR-013-GRAPH-001: N7 failures are explicit NodeResult failures."""
        from src.analysis.adapters.graph import nodes_extended

        class FailingGenerateRaciUseCase:
            def __init__(self, ai: Any) -> None:
                self.ai = ai

            async def execute(self, _cmd: Any) -> object:
                raise RuntimeError("raci generation failed")

        ai = _FakeAI()
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )
        monkeypatch.setattr(nodes_extended, "GenerateRaciUseCase", FailingGenerateRaciUseCase)
        persisted: list[NodeResult] = []
        monkeypatch.setattr(
            nodes_extended,
            "_persist_node_error",
            lambda _state, result: persisted.append(result),
        )
        result = await nodes_extended.raci_generator_node(
            _make_state(
                extracted_stakeholders=[{"name": "A"}],
                extracted_wbs=[{"code": "1.1"}],
            )
        )
        assert result["raci_matrix"] == []
        node_result = result["node_results"][-1]
        assert node_result.node == "raci_generator"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert persisted == [node_result]

    @pytest.mark.asyncio
    async def test_missing_inputs_returns_skipped_node_result(self) -> None:
        """TS-ADR-013-GRAPH-001: N7 skip paths are explicit NodeResult skips."""
        from src.analysis.adapters.graph import nodes_extended

        result = await nodes_extended.raci_generator_node(_make_state())

        assert result["raci_matrix"] == []
        node_result = result["node_results"][-1]
        assert node_result.node == "raci_generator"
        assert node_result.status is NodeStatus.SKIPPED
        assert node_result.degradation_reason == "missing_stakeholders_or_wbs"


# ── N9 budget_parser_extended_node ──────────────────────────────────────────


class TestBudgetParserExtendedNodeDelegation:
    @pytest.mark.asyncio
    async def test_sets_bom_items_and_confidence(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes_extended

        ai = _FakeAI(payload={"items": [{"name": "Steel", "amount": 100.0}]})
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )

        result = await nodes_extended.budget_parser_extended_node(
            _make_state(document_text="budget", anonymized_text="")
        )
        assert result["bom_items"] == [
            {
                "name": "Steel",
                "amount": 100.0,
                "currency": "EUR",
                "category": "general",
                "quantity": None,
                "unit": None,
                "unit_price": None,
                "cost_code": None,
            }
        ]
        assert result["confidence_score"] == pytest.approx(0.7)

    @pytest.mark.asyncio
    async def test_empty_items_zero_confidence(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes_extended

        ai = _FakeAI(payload={"items": []})
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )
        result = await nodes_extended.budget_parser_extended_node(
            _make_state(document_text="budget")
        )
        assert result["bom_items"] == []
        assert result["confidence_score"] == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_prefers_anonymized_text(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes_extended

        ai = _FakeAI(payload={"items": [{"name": "X"}]})
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )
        await nodes_extended.budget_parser_extended_node(
            _make_state(document_text="orig", anonymized_text="anon version")
        )
        # AI received anonymized text, not original
        assert ai.calls[0][1] == "anon version"

    @pytest.mark.asyncio
    async def test_contract_validation_failure_emits_failed_node_result(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N9 rejects hallucinated budget fields as NodeResult failures."""
        from src.analysis.adapters.graph import nodes_extended
        from src.analysis.application import parse_budget_use_case as parse_module

        class _ParseBudgetUseCase:
            def __init__(self, ai: Any) -> None:
                self.ai = ai

            async def execute(self, _command: Any) -> Any:
                await asyncio.sleep(0)
                return parse_module.ParseBudgetResult(
                    bom_items=[{"name": "Steel", "hallucinated_field": "x"}],
                    confidence_score=0.7,
                )

        monkeypatch.setattr(nodes_extended, "ParseBudgetUseCase", _ParseBudgetUseCase)
        result = await nodes_extended.budget_parser_extended_node(
            _make_state(document_text="budget")
        )

        node_result = result["node_results"][-1]
        assert node_result.node == "budget_parser"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None


class TestCitationValidatorNodeTyping:
    @pytest.mark.asyncio
    async def test_validates_and_stores_citation_dicts(self) -> None:
        """TS-ADR-013-GRAPH-001: N15 validates Citation contracts and emits NodeResult."""
        from src.analysis.adapters.graph import nodes_extended

        text = "Clause 1 requires delivery by milestone A."
        result = await nodes_extended.citation_validator_node(
            _make_state(
                document_text=text,
                extracted_risks=[
                    {
                        "title": "Delivery risk",
                        "description": "Delivery risk.",
                        "source_quote": text,
                    }
                ],
            )
        )

        assert result["citations"]
        assert isinstance(result["citations"][0], dict)
        assert result["citations"][0]["quote"] == text
        node_result = result["node_results"][-1]
        assert node_result.node == "citation_validator"
        assert node_result.status is NodeStatus.OK
        assert node_result.data["validation_passed"] is True

    @pytest.mark.asyncio
    async def test_validation_failure_returns_failed_node_result(self, monkeypatch) -> None:
        """TS-ADR-013-GRAPH-001: N15 failures are explicit NodeResult failures."""
        from src.analysis.adapters.graph import nodes_extended
        from src.analysis.domain import citation_validation

        class FailingCitationValidatorService:
            def validate(self, *_args: object, **_kwargs: object) -> object:
                raise RuntimeError("citation validation failed")

        monkeypatch.setattr(
            citation_validation,
            "CitationValidatorService",
            FailingCitationValidatorService,
        )
        persisted: list[NodeResult] = []
        monkeypatch.setattr(
            nodes_extended,
            "_persist_node_error",
            lambda _state, result: persisted.append(result),
        )

        result = await nodes_extended.citation_validator_node(
            _make_state(document_text="source")
        )

        assert result["citations"] == []
        assert result["citation_validation_passed"] is False
        node_result = result["node_results"][-1]
        assert node_result.node == "citation_validator"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert persisted == [node_result]


# ── Phase 4: conditional edge routing ───────────────────────────────────────


class TestCritiqueRouter:
    def test_hitl_path(self, monkeypatch) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        assert (
            _next_after_critique_v2(_make_state(human_approval_required=True))
            == "human_interrupt"
        )

    def test_retry_contract_branch(self, monkeypatch) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        assert (
            _next_after_critique_v2(
                _make_state(critique_notes="x", retry_count=1, doc_type="contract")
            )
            == "risk_extractor"
        )

    def test_retry_budget_branch(self, monkeypatch) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        assert (
            _next_after_critique_v2(
                _make_state(critique_notes="x", retry_count=1, doc_type="budget")
            )
            == "budget_parser"
        )

    def test_retry_default_branch(self, monkeypatch) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_SKIP_HITL", raising=False)
        assert (
            _next_after_critique_v2(
                _make_state(critique_notes="x", retry_count=1, doc_type="technical_spec")
            )
            == "wbs_extractor"
        )

    def test_ok_proceeds_to_enrichment(self) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        assert _next_after_critique_v2(_make_state()) == "stakeholder_extractor"

    def test_mock_mode_preserves_required_hitl(self, monkeypatch) -> None:
        from src.analysis.adapters.graph.workflow import _next_after_critique_v2

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        assert (
            _next_after_critique_v2(_make_state(human_approval_required=True))
            == "human_interrupt"
        )


# ── N17 save_to_db_node short-circuit ───────────────────────────────────────


class TestSaveToDbNodeShortCircuit:
    @pytest.mark.asyncio
    async def test_skips_without_tenant(self) -> None:
        from src.analysis.adapters.graph import nodes

        result = await nodes.save_to_db_node(_make_state(tenant_id=None))
        assert result.get("analysis_id") is None

    @pytest.mark.asyncio
    async def test_success_emits_ok_node_result(self, monkeypatch) -> None:
        """TS-ADR-013-GRAPH-001: N17 success writes a graph-completed snapshot trigger."""
        from src.analysis.adapters.graph import nodes
        from src.analysis.application import persist_analysis_use_case as persist_module

        analysis_id = uuid4()

        class _PersistUseCase:
            def __init__(self, **_kwargs: Any) -> None:
                """Intentional no-op test double initializer."""

            async def execute(self, _command: Any) -> Any:
                await asyncio.sleep(0)
                return persist_module.PersistAnalysisResult(analysis_id=analysis_id)

        monkeypatch.setattr(persist_module, "PersistAnalysisUseCase", _PersistUseCase)
        monkeypatch.setattr(
            nodes,
            "get_session_with_tenant",
            lambda tenant_id: _AsyncContext(value=object()),
            raising=False,
        )
        trigger_calls: list[dict[str, Any]] = []

        async def _record_trigger(**kwargs: Any) -> UUID:
            trigger_calls.append(kwargs)
            return uuid4()

        monkeypatch.setattr(
            nodes,
            "record_project_event_and_enqueue_snapshot",
            _record_trigger,
            raising=False,
        )

        result = await nodes.save_to_db_node(_make_state())

        assert result["analysis_id"] == str(analysis_id)
        node_result = result["node_results"][-1]
        assert node_result.node == "save_to_db"
        assert node_result.status is NodeStatus.OK
        assert node_result.data == {"analysis_id": str(analysis_id)}
        assert trigger_calls == [
            {
                "project_id": UUID(result["project_id"]),
                "tenant_id": UUID(result["tenant_id"]),
                "event_type": "graph.completed",
                "payload": {
                    "analysis_id": str(analysis_id),
                    "document_id": result["document_id"],
                },
                "trigger": nodes.SnapshotTrigger.GRAPH_COMPLETED,
                "actor": "analysis_graph",
            }
        ]

    @pytest.mark.asyncio
    async def test_db_failure_emits_failed_node_result_and_persists_error(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N17 persistence failures are NodeResult failures, not silent saves."""
        from src.analysis.adapters.graph import nodes
        from src.analysis.application import persist_analysis_use_case as persist_module

        persisted: list[NodeResult] = []

        class _PersistUseCase:
            def __init__(self, **_kwargs: Any) -> None:
                """Intentional no-op test double initializer."""

            async def execute(self, _command: Any) -> Any:
                raise RuntimeError("database unavailable")

        monkeypatch.setattr(persist_module, "PersistAnalysisUseCase", _PersistUseCase)
        monkeypatch.setattr(
            nodes,
            "get_session_with_tenant",
            lambda tenant_id: _AsyncContext(value=object()),
            raising=False,
        )
        monkeypatch.setattr(
            nodes,
            "_persist_node_error",
            lambda state, result: persisted.append(result),
            raising=False,
        )

        result = await nodes.save_to_db_node(_make_state())

        assert result.get("analysis_id") is None
        node_result = result["node_results"][-1]
        assert node_result.node == "save_to_db"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert node_result.error.message == "database unavailable"
        assert persisted == [node_result]


# ── N4 / N5 non-mock delegation to tool registry ────────────────────────────


class TestExtractorAIToolDelegation:
    @pytest.fixture(autouse=True)
    def isolate_disclosure_port(self, monkeypatch):
        from contextlib import asynccontextmanager

        from src.analysis.adapters.graph import nodes

        @asynccontextmanager
        async def isolated_admission(_state, _path):
            yield

        monkeypatch.setattr(nodes, "bind_document_egress", isolated_admission)

    @pytest.mark.asyncio
    async def test_risk_extractor_uses_tool_registry(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_risks"] = [{"title": "T", "description": "Risk T"}]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _fake_tool

        # Patch the lazy import site.
        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(_make_state(document_text="real text"))
        assert isinstance(result["extracted_risks"][0], dict)
        assert result["extracted_risks"][0]["title"] == "T"

    @pytest.mark.asyncio
    async def test_risk_extractor_success_emits_ok_node_result(self, monkeypatch) -> None:
        """TS-ADR-013-GRAPH-001: N4 successful tool calls emit an OK NodeResult."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        risk = {"title": "Delay", "description": "Delay penalty exposure."}

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_risks"] = [risk]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "risk_extractor"
        assert node_result.status is NodeStatus.OK
        assert isinstance(result["extracted_risks"][0], dict)
        assert node_result.data == result["extracted_risks"]

    @pytest.mark.asyncio
    async def test_risk_extractor_contract_validation_failure_emits_failed_node_result(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N4 rejects hallucinated risk fields as NodeResult failures."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_risks"] = [
                {
                    "title": "Delay",
                    "description": "Delay penalty exposure.",
                    "hallucinated_field": "not in contract",
                }
            ]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "risk_extractor"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None

    @pytest.mark.asyncio
    async def test_n4_failed_tool_result_persists_sanitized_failure_class(
        self, monkeypatch
    ) -> None:
        """A failed ToolResult must not disappear as an untraceable empty N4."""
        import sys
        import types

        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        persisted: list[NodeResult] = []

        async def _fake_tool(state):
            state["extracted_risks"] = []
            state["risk_extraction_error_type"] = "ToolValidationError"
            return state

        fake = types.ModuleType("src.core.ai.tools")
        fake.get_tool = lambda name, *, version: _fake_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake)
        monkeypatch.setattr(
            nodes, "_persist_node_error",
            lambda _state, record: persisted.append(record),
        )

        result = await nodes.risk_extractor_node(
            _make_state(document_text="The contractor must pay a penalty.")
        )
        failure = result["node_results"][-1]
        assert failure.status is NodeStatus.FAILED
        assert failure.error is not None
        assert failure.error.error_type == "ToolValidationError"
        assert failure.error.message == "N4 extraction failed or returned no risk items"
        assert persisted == [failure]
        assert result["extracted_risks"] == []
        assert result["confidence_score"] is None

    @pytest.mark.asyncio
    async def test_risk_extractor_tool_exception_emits_failed_node_result(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N4 tool exceptions are explicit failures, not silent empty risks."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        persisted: list[NodeResult] = []

        async def _fake_tool(_state):
            raise RuntimeError("risk tool unavailable")

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)
        monkeypatch.setattr(
            nodes,
            "_persist_node_error",
            lambda state, result: persisted.append(result),
            raising=False,
        )

        result = await nodes.risk_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "risk_extractor"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert node_result.error.message == "risk tool unavailable"
        assert persisted == [node_result]

    @pytest.mark.asyncio
    async def test_risk_extractor_returns_honest_empty_when_ai_tool_returns_empty(
        self, monkeypatch
    ) -> None:
        """TS-HOTFIX-ANALYSIS-HONEST-RISK-001: empty AI output must not fabricate risks."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _failed_tool(state):
            await asyncio.sleep(0)
            state["extracted_risks"] = []
            state["confidence_score"] = 0.0
            state["critique_notes"] = "Risk extraction failed"
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _failed_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(
            _make_state(document_text="Daily penalty 2% for delay.")
        )

        assert result["extracted_risks"] == []
        # Empty extraction is unmeasured, never a synthetic 0.25.
        assert result["confidence_score"] is None
        assert "no risks extracted" in result["critique_notes"].lower()

    @pytest.mark.asyncio
    async def test_risk_extractor_tool_failure_returns_honest_empty_result(
        self, monkeypatch
    ) -> None:
        """Test Suite ID: TS-HOTFIX-ANALYSIS-HONEST-RISK-001."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _failing_tool(_state):
            raise RuntimeError("JSON parse failed at char 12: invalid schema")

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _failing_tool

        import sys
        import types

        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(
            _make_state(document_text="real text", confidence_score=0.33)
        )

        assert result["extracted_risks"] == []
        # A failed extraction measured nothing; the prior 0.33 is obsolete.
        assert result["confidence_score"] is None
        assert any(
            "RuntimeError" in message.content
            and "JSON parse failed" in message.content
            for message in result["messages"]
        )

    @pytest.mark.asyncio
    async def test_risk_extractor_tool_empty_returns_honest_degraded_result(
        self, monkeypatch
    ) -> None:
        """Test Suite ID: TS-HOTFIX-ANALYSIS-HONEST-RISK-001."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _empty_tool(state):
            await asyncio.sleep(0)
            state["extracted_risks"] = []
            state["confidence_score"] = 0.7
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("risk_extraction", "1.0")
            return _empty_tool

        import sys
        import types

        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(
            _make_state(document_text="real text", confidence_score=0.25)
        )

        assert result["extracted_risks"] == []
        # Neither the tool-reported 0.7 nor the prior 0.25 describes zero risks.
        assert result["confidence_score"] is None
        assert any(
            message.content == "N4 risk_extractor: input_doc_chars=9 risks_emitted=0"
            for message in result["messages"]
        )
        assert any(
            "AI risk extraction failed/empty" in message.content
            for message in result["messages"]
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", ["mock", "exception", "empty"])
    async def test_risk_extractor_never_carries_stale_high_confidence(
        self, monkeypatch, path
    ) -> None:
        """PQ-HITL-02 negative: an earlier attempt's 0.95 must not certify an unmeasured retry."""
        import sys
        import types

        from src.analysis.adapters.graph import nodes

        if path == "mock":
            monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        else:
            monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

            async def _tool(state):
                await asyncio.sleep(0)
                if path == "exception":
                    raise RuntimeError("upstream model timeout")
                state["extracted_risks"] = []
                state["confidence_score"] = 0.9
                return state

            fake_mod = types.ModuleType("src.core.ai.tools")
            fake_mod.get_tool = lambda name, *, version: _tool
            monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.risk_extractor_node(
            _make_state(document_text="real text", confidence_score=0.95, retry_count=1)
        )

        assert result["extracted_risks"] == []
        assert result["confidence_score"] is None
        assert result["confidence_score"] != pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_risk_extractor_unmeasured_failure_routes_to_hitl_not_auto_ok(
        self, monkeypatch
    ) -> None:
        """PQ-HITL-02 negative: failed N4 + OK critique must still require a human."""
        from src.analysis.adapters.graph import nodes
        from src.analysis.domain.critique_evaluation import CritiqueEvaluationService

        monkeypatch.setenv("C2PRO_AI_MOCK", "1")
        result = await nodes.risk_extractor_node(
            _make_state(document_text="real text", confidence_score=0.95)
        )
        evaluation = CritiqueEvaluationService().evaluate_critique(
            critique_status="OK",
            critique_notes="",
            confidence=result["confidence_score"],
            retry_count=0,
        )
        assert evaluation.confidence is None
        assert evaluation.human_approval_required is True

    @pytest.mark.asyncio
    async def test_wbs_extractor_uses_tool_registry(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_wbs"] = [{"code": "W", "name": "Work package"}]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("wbs_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.wbs_extractor_node(_make_state(document_text="real text"))
        assert isinstance(result["extracted_wbs"][0], dict)
        assert result["extracted_wbs"][0]["code"] == "W"

    @pytest.mark.asyncio
    async def test_wbs_extractor_success_emits_ok_node_result(self, monkeypatch) -> None:
        """TS-ADR-013-GRAPH-001: N5 successful tool calls emit an OK NodeResult."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        wbs_item = {"code": "W", "name": "Work package"}

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_wbs"] = [wbs_item]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("wbs_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.wbs_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "wbs_extractor"
        assert node_result.status is NodeStatus.OK
        assert isinstance(result["extracted_wbs"][0], dict)
        assert node_result.data == result["extracted_wbs"]

    @pytest.mark.asyncio
    async def test_wbs_extractor_contract_validation_failure_emits_failed_node_result(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N5 rejects hallucinated WBS fields as NodeResult failures."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)

        async def _fake_tool(state):
            await asyncio.sleep(0)
            state["extracted_wbs"] = [
                {"code": "W", "name": "Work package", "hallucinated_field": "x"}
            ]
            return state

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("wbs_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)

        result = await nodes.wbs_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "wbs_extractor"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None

    @pytest.mark.asyncio
    async def test_wbs_extractor_tool_exception_emits_failed_node_result(
        self, monkeypatch
    ) -> None:
        """TS-ADR-013-GRAPH-001: N5 tool exceptions are explicit failures, not silent empty WBS."""
        from src.analysis.adapters.graph import nodes

        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        persisted: list[NodeResult] = []

        async def _fake_tool(_state):
            raise RuntimeError("wbs tool unavailable")

        def _fake_get_tool(name, *, version):
            assert (name, version) == ("wbs_extraction", "1.0")
            return _fake_tool

        import sys
        import types
        fake_mod = types.ModuleType("src.core.ai.tools")
        fake_mod.get_tool = _fake_get_tool
        monkeypatch.setitem(sys.modules, "src.core.ai.tools", fake_mod)
        monkeypatch.setattr(
            nodes,
            "_persist_node_error",
            lambda state, result: persisted.append(result),
            raising=False,
        )

        result = await nodes.wbs_extractor_node(_make_state(document_text="real text"))

        node_result = result["node_results"][-1]
        assert node_result.node == "wbs_extractor"
        assert node_result.status is NodeStatus.FAILED
        assert node_result.error is not None
        assert node_result.error.message == "wbs tool unavailable"
        assert persisted == [node_result]

    @pytest.mark.asyncio
    async def test_budget_parser_delegates_to_extended(self, monkeypatch) -> None:
        from src.analysis.adapters.graph import nodes, nodes_extended

        ai = _FakeAI(payload={"items": [{"name": "Steel"}]})
        monkeypatch.setattr(
            nodes_extended, "get_ai_service", lambda tenant_id: ai, raising=False
        )
        result = await nodes.budget_parser_node(_make_state(document_text="budget"))
        assert len(result["bom_items"]) == 1
