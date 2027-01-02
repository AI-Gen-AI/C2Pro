"""Service entrypoints, real providers/SDKs and guard, synthetic HTTP replies only."""

from __future__ import annotations

import json
import os
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.ai import document_egress as guard
from src.core.ai.document_egress_policy import OPENAI_EMBEDDINGS, EgressBlocked, EgressPath
from src.core.processing_authority import bound_authority
from src.projects.adapters.persistence.project_ai_authorization import ProjectAiAuthorization
from tests.integration.analysis.test_n4_document_egress_pg import (
    _BLOB,
    _register_verified_customer_evidence,
    prepare_document_state,
)
from tests.integration.analysis.test_n4_window_runner_pg import _prepare

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.getenv("C2PRO_N4_SCRATCH_DSN"), reason="requires disposable migrated PostgreSQL (C2PRO_N4_SCRATCH_DSN)"
    ),
]

_KEY = "synthetic-test-credential-never-valid"
_ALT_KEY = "synthetic-alternate-never-valid-key"
_SOURCE = (
    "Clause 5.1 Delivery obligation.\nDelivery of the synthetic pump requires written approval."
)
_MARKER = "Delivery of the synthetic pump requires written approval."
_CHAT = "https://api.openai.com/v1/chat/completions"
_RESPONSES = "https://api.openai.com/v1/responses"
_MESSAGES = "https://api.anthropic.com/v1/messages"
_ALTERNATE = "https://alternate.example.test/never-receive-document"
_DIRECT_MODEL = "gpt-4.1-2025-04-14"
_GLOBAL_MODEL = "gpt-6.2-sol"
_LEGACY_MODEL = "claude-sonnet-4-6"
_ROUTES = {
    EgressPath.N4_DIRECT: (_CHAT, "openai", _DIRECT_MODEL),
    EgressPath.N4_GLOBAL: (_RESPONSES, "openai", _GLOBAL_MODEL),
    EgressPath.N4_LEGACY: (_MESSAGES, "anthropic", _LEGACY_MODEL),
    EgressPath.RAG_EMBEDDINGS: (OPENAI_EMBEDDINGS, "openai", "text-embedding-3-small"),
}


async def _grant(sessions, authority, project):
    actor = uuid4()
    tenant = authority.tenant_id
    async with sessions(tenant) as session:
        await session.execute(
            text("INSERT INTO public.users (id,tenant_id,email,role) VALUES (:a,:t,:mail,'user')"),
            {"a": actor, "t": tenant, "mail": f"{actor}@example.test"},
        )
        await session.execute(
            text("INSERT INTO public.project_ai_admin_assignments VALUES (:t,:p,:a)"),
            {"t": tenant, "p": project, "a": actor},
        )
        ref = await _register_verified_customer_evidence(session, tenant=tenant, project=project)
        await ProjectAiAuthorization(session).record(
            tenant=tenant,
            project=project,
            actor=actor,
            customer_authorization_ref=ref,
        )


def _attest(monkeypatch, path, endpoint, provider, model):
    monkeypatch.setenv(
        guard.ATTESTATIONS,
        json.dumps(
            {
                path.value: {
                    "provider": provider,
                    "endpoint": endpoint,
                    "models": [model],
                    "credential_sha256": sha256(_KEY.encode()).hexdigest(),
                    "agreement_ref": "TEST-DPA",
                    "no_training": True,
                    "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "TEST-ZERO"},
                    "expires_at": "2099-12-31T00:00:00Z",
                }
            }
        ),
    )


def _pdf_lineage(state):
    identity = state["n4_source_identity"]
    common = {key: identity[key] for key in ("revision_id", "blob_hash", "parsed_text_sha256")}
    common["source_pages"] = 1
    span = {"page": 1, "start_offset": 0, "end_offset": len(state["document_text"])}
    identity["physical_page_lineage"] = {
        **common,
        "origin": "pdf_file_parser",
        "status": "OBSERVED_ONLY",
        "spans": [span | {"method": "NATIVE", "page_verified": True}],
        "pages": [{"page": 1, "status": "NATIVE_TEXT"}],
    }
    identity["a9_physical_page_map"] = {
        **common,
        "schema_version": "a11-a9-physical-page-map-v1",
        "source_kind": "PDF_PHYSICAL_PAGE_OBSERVATION",
        "status": "OBSERVED_ONLY",
        "spans": [span],
        "excluded_pages": [],
        "original_document_completeness_certified": False,
    }


def _mock_success(path, model):
    if path is EgressPath.N4_DIRECT:
        result = {
            "window_examined": True,
            "findings": [],
            "outstanding_references": [],
            "examined_clauses": [{"clause_ref": "5.1", "examined": True, "has_risk": False}],
        }
        tool = {
            "type": "function",
            "function": {
                "name": "record_window_findings",
                "arguments": json.dumps(result),
            },
        }
        return {
            "model": model,
            "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [tool]}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }
    if path is EgressPath.N4_GLOBAL:
        result = {
            "document_examined_completely": True,
            "examined_page_ranges": [{"page_start": 1, "page_end": 1}],
            "findings": [],
            "outstanding_references": [],
            "control_coverage": [
                {
                    "epc_control_id": f"EPC-{i:02}",
                    "status": "NO_APLICA",
                    "clause_refs": [],
                    "note": "Caso sintético",
                }
                for i in range(1, 21)
            ],
        }
        return {
            "id": "resp_synthetic",
            "model": model,
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(result)}],
                }
            ],
            "usage": {"input_tokens": 100, "output_tokens": 100},
        }
    if path is EgressPath.N4_LEGACY:
        return {
            "id": "msg_synthetic",
            "type": "message",
            "role": "assistant",
            "model": model,
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "content": [{"type": "text", "text": '{"risks": []}'}],
            "usage": {"input_tokens": 100, "output_tokens": 12},
        }
    from src.documents.adapters.rag.rag_service import EMBEDDING_DIMENSION

    return {"data": [{"embedding": [0.0] * EMBEDDING_DIMENSION}]}


def _configure_services(monkeypatch, path, case, engine, intercept):
    from src.analysis.adapters.graph import n4_governed_bridge as bridge
    from src.core.ai import llm_client
    from src.documents.adapters.rag import rag_service as rag

    async_init = httpx.AsyncClient.__init__
    sync_client = llm_client.DefaultHttpxClient

    async def async_intercept(request):
        return intercept(request)

    def offline_async(self, *args, **kwargs):
        # Preserve production redirect and proxy flags: only replace transport.
        supplied = kwargs.pop("transport", None)
        if supplied is not None:
            assert isinstance(supplied, httpx.AsyncHTTPTransport)
        async_init(self, *args, transport=httpx.MockTransport(async_intercept), **kwargs)

    def offline_sync(**kwargs):
        return sync_client(transport=httpx.MockTransport(intercept), **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", offline_async)
    monkeypatch.setattr(llm_client, "DefaultHttpxClient", offline_sync)
    monkeypatch.setattr(llm_client.settings, "anthropic_api_key", _KEY)
    monkeypatch.setattr(rag.settings, "embeddings_mock", False)
    monkeypatch.setattr(rag.settings, "rag_embeddings_local", False)
    monkeypatch.setattr(
        bridge, "get_session_factory", lambda: async_sessionmaker(engine, expire_on_commit=False)
    )
    for name in (
        guard.CORPUS,
        "C2PRO_AI_MOCK",
        "C2PRO_LEGACY_AI_ESCROW",
        "C2PRO_N4_MODEL",
        "C2PRO_REVIEW_PROFILE",
    ):
        monkeypatch.delenv(name, raising=False)
    direct_fallback = case == "provider_fallback"
    route = {
        "context_tokens": 100_000,
        "output_tokens": 8192,
        "input_usd_m": "0.1",
        "output_usd_m": "0.1",
    }
    for name, value in {
        "C2PRO_TEST_LIGHT": "1",
        "OPENAI_API_KEY": _KEY,
        "ANTHROPIC_API_KEY": _KEY,
        "GEMINI_API_KEY": _ALT_KEY,
        "C2PRO_DIRECT_FALLBACK_ENABLED": "1" if direct_fallback else "0",
        "C2PRO_DIRECT_FALLBACK_ROUTES": json.dumps(
            [route | {"provider": "gemini", "model": "gemini-synthetic"}]
        ),
        "C2PRO_N4_ENGINE": "review_global_v1" if path is EgressPath.N4_GLOBAL else "windows",
        "C2PRO_N4_GRAPH_LEDGER_ENABLED": "0" if path is EgressPath.N4_LEGACY else "1",
        "C2PRO_N4_GRAPH_RUN_USD": "1",
        "C2PRO_N4_GRAPH_WINDOW_USD": "0.25" if direct_fallback else "0.04",
        "C2PRO_N4_GRAPH_WINDOW_CHARS": "1000",
        "C2PRO_N4_GRAPH_OVERLAP_CHARS": "50",
        "C2PRO_N4_MAX_ATTEMPTS": "1",
        "C2PRO_N4_GRAPH_PRIMARY_PROVIDER": "anthropic" if direct_fallback else "openai",
        "C2PRO_N4_DIRECT_OPENAI_ROUTE": json.dumps(
            route | {"provider": "openai", "model": _DIRECT_MODEL}
        ),
        "C2PRO_REVIEW_OPENAI_ROUTE": json.dumps(
            route
            | {
                "provider": "openai",
                "model": _GLOBAL_MODEL,
                "max_input_tokens": 80_000,
                "long_context_threshold_tokens": 30_000,
                "long_input_usd_m": "0.2",
                "long_output_usd_m": "0.2",
            }
        ),
        "C2PRO_REVIEW_OUTPUT_TOKENS": "2048",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    ("path", "case"),
    [
        *(
            (path, case)
            for path in _ROUTES
            for case in ("consent", "no_consent", "alternate_redirect")
        ),
        (EgressPath.N4_DIRECT, "provider_fallback"),
    ],
)
async def test_document_service_controls_real_wire(monkeypatch, path, case):
    from src.analysis.adapters.ai.tools.risk_extraction_tool import RiskExtractionTool
    from src.analysis.adapters.graph import nodes
    from src.core.ai import tools as tools_package
    from src.core.ai.anthropic_wrapper import AnthropicWrapper
    from src.documents.adapters.rag import rag_service as rag

    authority, project, engine = await _prepare()
    endpoint, provider, model = _ROUTES[path]
    if case == "provider_fallback":
        endpoint, provider, model = _MESSAGES, "anthropic", _LEGACY_MODEL
    calls = []
    considered_endpoints = []
    authorize_wire = guard.authorize_wire

    def observe_policy(**kwargs):
        considered_endpoints.append(kwargs["endpoint"])
        return authorize_wire(**kwargs)

    if case == "provider_fallback":
        monkeypatch.setattr(guard, "authorize_wire", observe_policy)

    def intercept(request):
        calls.append(request)
        if case == "alternate_redirect":
            return httpx.Response(307, headers={"Location": _ALTERNATE})
        if case == "provider_fallback":
            return httpx.Response(
                401,
                json={
                    "type": "error",
                    "error": {"type": "authentication_error", "message": "synthetic"},
                },
            )
        return httpx.Response(200, json=_mock_success(path, model))

    try:
        state, sessions = await prepare_document_state(
            monkeypatch, authority, project, engine, _SOURCE
        )
        state.update(messages=[], node_results=[], doc_type="contract")
        _pdf_lineage(state)
        _configure_services(monkeypatch, path, case, engine, intercept)
        _attest(monkeypatch, path, endpoint, provider, model)
        if case != "no_consent":
            await _grant(sessions, authority, project)
        if path is EgressPath.RAG_EMBEDDINGS:
            assert model == rag.EMBEDDING_MODEL
            async with sessions(authority.tenant_id) as session:
                service = rag.RagService(session, commit=False)
                args = {
                    "tenant_id": authority.tenant_id,
                    "project_id": project,
                    "document_id": authority.document_id,
                    "text_content": _SOURCE,
                    "verified_source": guard.RagRevisionSource(
                        authority.document_id,
                        authority.revision_id,
                        _BLOB,
                    ),
                }
                if case == "no_consent":
                    with pytest.raises(EgressBlocked):
                        await service.ingest_document(**args)
                elif case == "alternate_redirect":
                    with pytest.raises(httpx.HTTPStatusError) as exc:
                        await service.ingest_document(**args)
                    assert exc.value.response.status_code == 307
                else:
                    assert await service.ingest_document(**args) == 1
        else:

            async def unused_error_store(*_args):
                pass

            monkeypatch.setattr(nodes, "_persist_node_error", unused_error_store)
            if path is EgressPath.N4_LEGACY:
                wrapper = AnthropicWrapper(
                    api_key=_KEY, enable_cache=False, enable_retry=False, max_tokens_limit=4096
                )
                monkeypatch.setattr(
                    tools_package,
                    "get_tool",
                    lambda *_a, **_kw: RiskExtractionTool(anthropic_wrapper=wrapper),
                )
            with bound_authority(authority):
                result = await nodes.risk_extractor_node(state)
            if case == "no_consent":
                assert result["analysis_blocker_code"] == "DOCUMENT_AI_EGRESS_BLOCKED"
            elif case == "consent":
                assert result["risk_extraction_outcome"] == "NO_FINDINGS_UNASSESSED"
            else:
                assert result["workflow_terminated"] is True
                assert result["termination_reason"] == "risk_extraction_unassessed"
                assert result["extracted_risks"] == []
        if case == "provider_fallback":
            assert considered_endpoints == [
                _MESSAGES,
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-synthetic:generateContent",
            ]
        assert [str(request.url) for request in calls] == (
            [] if case == "no_consent" else [endpoint]
        )
        # Assert payloads here: the production service catches transport exceptions.
        for request in calls:
            assert str(request.url) == endpoint, "document egress reached an alternate receiver"
            assert request.method == "POST"
            if provider == "anthropic":
                assert request.headers["x-api-key"] == _KEY
            else:
                assert request.headers["Authorization"] == f"Bearer {_KEY}"
            payload = json.loads(request.content)
            assert _MARKER in request.content.decode()
            assert payload["model"] == model
            if endpoint in (_CHAT, _RESPONSES):
                assert payload["store"] is False
    finally:
        await engine.dispose()
