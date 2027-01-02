"""Document disclosure admission against disposable PostgreSQL and offline HTTP."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.ai import document_egress as guard
from src.core.ai.document_egress_policy import EgressBlocked, EgressPath
from src.core.processing_authority import bound_authority, heartbeat
from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    ProjectAiGrantBusy,
    ProjectAiGrantDenied,
    RevocationReason,
)
from tests.integration.analysis.test_n4_window_runner_pg import _prepare

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("C2PRO_N4_SCRATCH_DSN"),
        reason="requires disposable migrated PostgreSQL (C2PRO_N4_SCRATCH_DSN)",
    ),
]

_ENDPOINTS = {
    EgressPath.N3: ("https://api.anthropic.com/v1/messages", "anthropic", None),
    EgressPath.N4_LEGACY: ("https://api.anthropic.com/v1/messages", "anthropic", None),
    EgressPath.N4_DIRECT: ("https://api.openai.com/v1/chat/completions", "openai", False),
    EgressPath.N4_GLOBAL: ("https://api.openai.com/v1/responses", "openai", False),
}
_KEY = "synthetic-test-dispatch-key"
_MODEL = "synthetic-test-model"
_BLOB = "a" * 64
_original = "The contractor shall document every schedule change."


async def prepare_document_state(monkeypatch, authority, project, engine, original=_original):
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def tenant_session(tenant):
        async with sessions.begin() as session:
            await session.execute(
                text("SELECT set_config('app.current_tenant', :id, true)"), {"id": str(tenant)}
            )
            yield session

    monkeypatch.setattr(guard, "get_session_with_tenant", tenant_session)
    revision = str(authority.revision_id)
    digest = sha256(original.encode()).hexdigest()
    async with tenant_session(authority.tenant_id) as session:
        await session.execute(
            text("""
            UPDATE public.documents SET document_metadata = CAST(:metadata AS jsonb) WHERE id=:document
        """),
            {
                "metadata": json.dumps(
                    {
                        "parsed_text_revision_id": revision,
                        "n12_parsed_text_sha256_by_revision": {revision: digest},
                    }
                ),
                "document": authority.document_id,
            },
        )
    state = {
        "tenant_id": str(authority.tenant_id),
        "project_id": str(project),
        "document_id": str(authority.document_id),
        "document_revision_id": revision,
        "document_text": original,
        "anonymized_text": original,
        "pii_anonymization_complete": True,
        "n4_source_identity": {
            "tenant_id": str(authority.tenant_id),
            "project_id": str(project),
            "document_id": str(authority.document_id),
            "revision_id": revision,
            "parsed_text_sha256": digest,
            "blob_hash": _BLOB,
            "source_kind": "REVISION_PINNED_PARSER_TEXT",
            "parser_coverage_status": "UNVERIFIED",
            "parser_origin": "pdf_file_parser",
            "original_document_completeness_certified": False,
        },
    }
    return state, tenant_session


async def _register_verified_customer_evidence(session, *, tenant, project, starts_later=False):
    reference = uuid4()
    await session.execute(
        text("""
        INSERT INTO public.project_ai_customer_authorizations
          (tenant_id,project_id,id,evidence_locator,verified_by,valid_from,valid_until)
        VALUES (:tenant,:project,:id,'fixture://customer-approval','synthetic-operator',
          clock_timestamp()+ CAST(:starts AS interval), clock_timestamp()+ interval '2 days')
        """),
        {
            "tenant": tenant,
            "project": project,
            "id": reference,
            "starts": timedelta(days=1 if starts_later else -1),
        },
    )
    return reference


@pytest.mark.parametrize("path", list(_ENDPOINTS))
async def test_no_dispatch_until_project_grant_and_wire_evidence_then_revoke(monkeypatch, path):
    a, project, engine = await _prepare()
    endpoint, provider, store = _ENDPOINTS[path]
    actor = uuid4()
    reference = uuid4()
    calls = []
    try:
        state, tenant_session = await prepare_document_state(monkeypatch, a, project, engine)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.delenv(guard.ATTESTATIONS, raising=False)

        async def change_consent(*, revoke=False, evidence=None):
            async with tenant_session(a.tenant_id) as session:
                await ProjectAiAuthorization(session).record(
                    tenant=a.tenant_id,
                    project=project,
                    actor=actor,
                    revoked_for=RevocationReason.CUSTOMER_WITHDREW if revoke else None,
                    customer_authorization_ref=None if revoke else (evidence or reference),
                )

        async def intercepted(request):
            calls.append(request)
            return httpx.Response(200, json={"test": "no network"})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(intercepted), trust_env=False
        ) as client:

            async def dispatch(*, key=_KEY, s=state, lock_test=False):
                with bound_authority(a):
                    async with guard.bind_document_egress(s, path):
                        async with guard.document_wire_guard(
                            endpoint=endpoint, model=_MODEL, credential=key, store=store
                        ):
                            if lock_test:
                                with pytest.raises(ProjectAiGrantBusy):
                                    await change_consent(revoke=True)

                                async def renew():
                                    async with tenant_session(a.tenant_id) as session:
                                        return await heartbeat(session, a)

                                assert await asyncio.wait_for(renew(), timeout=1.5)
                            return await client.post(endpoint, json={"input": s["anonymized_text"]})

            with pytest.raises(EgressBlocked):
                await dispatch(s=state | {"is_synthetic": True})
            with pytest.raises(ProjectAiGrantDenied):
                await change_consent()
            assert not calls
            async with tenant_session(a.tenant_id) as session:
                await session.execute(
                    text("""INSERT INTO public.users (id,tenant_id,email,role)
                 VALUES (:user,:tenant,:email,'user')"""),
                    {"user": actor, "tenant": a.tenant_id, "email": f"{actor}@example.test"},
                )
                await session.execute(
                    text("""INSERT INTO public.project_ai_admin_assignments (tenant_id,project_id,user_id)
                 VALUES (:tenant,:project,:user)"""),
                    {"user": actor, "tenant": a.tenant_id, "project": project},
                )
            # A project admin still cannot turn an arbitrary UUID into consent.
            with pytest.raises(ProjectAiGrantDenied):
                await change_consent()
            async with tenant_session(a.tenant_id) as session:
                other_project = uuid4()
                await session.execute(
                    text("""
                    INSERT INTO public.projects (id,tenant_id,name,project_type,status)
                    VALUES (:project,:tenant,'other synthetic project','construction','active')
                """),
                    {"project": other_project, "tenant": a.tenant_id},
                )
                other_project_ref = await _register_verified_customer_evidence(
                    session,
                    tenant=a.tenant_id,
                    project=other_project,
                )
                future_ref = await _register_verified_customer_evidence(
                    session,
                    tenant=a.tenant_id,
                    project=project,
                    starts_later=True,
                )
                reference = await _register_verified_customer_evidence(
                    session,
                    tenant=a.tenant_id,
                    project=project,
                )
            for invalid_ref in (future_ref, other_project_ref):
                with pytest.raises(ProjectAiGrantDenied):
                    await change_consent(evidence=invalid_ref)
            await change_consent()
            with pytest.raises(EgressBlocked):
                await dispatch()
            attestation = {
                path.value: {
                    "provider": provider,
                    "endpoint": endpoint,
                    "models": [_MODEL],
                    "credential_sha256": sha256(_KEY.encode()).hexdigest(),
                    "agreement_ref": "DPA-SYNTHETIC",
                    "no_training": True,
                    "retention": {
                        "mode": "zero",
                        "max_hours": 0,
                        "evidence_ref": "SETTINGS-SYNTHETIC",
                    },
                    "expires_at": "2099-12-31T00:00:00Z",
                }
            }
            monkeypatch.setenv(guard.ATTESTATIONS, json.dumps(attestation))
            with pytest.raises(EgressBlocked):
                await dispatch(key="rotated")
            with pytest.raises(EgressBlocked):
                await dispatch(s=state | {"anonymized_text": "forged"})
            assert not calls
            assert (await dispatch(lock_test=True)).is_success
            with bound_authority(a):
                async with guard.bind_document_egress(state, path):
                    # Revoke customer evidence after graph admission but before
                    # the provider call, without changing the latest grant event.
                    async with tenant_session(a.tenant_id) as session:
                        await session.execute(
                            text("""
                            UPDATE public.project_ai_customer_authorizations SET revoked_at=clock_timestamp()
                            WHERE tenant_id=:tenant AND project_id=:project AND id=:reference
                        """),
                            {"tenant": a.tenant_id, "project": project, "reference": reference},
                        )
                    with pytest.raises(EgressBlocked):
                        async with guard.document_wire_guard(
                            endpoint=endpoint,
                            model=_MODEL,
                            credential=_KEY,
                            store=store,
                        ):
                            await client.post(endpoint, json={"input": state["anonymized_text"]})
            assert len(calls) == 1
            await change_consent(revoke=True)
            with pytest.raises(EgressBlocked):
                await dispatch()
            assert len(calls) == 1
            monkeypatch.setenv(guard.CORPUS, json.dumps([_BLOB]))
            assert (await dispatch()).is_success
            assert len(calls) == 2
        async with tenant_session(a.tenant_id) as session:
            rows = await session.execute(
                text("""SELECT kind,project_sequence,actor_id,
                decided_at,reason,customer_authorization_ref FROM public.project_ai_authorization_events
                WHERE tenant_id=:tenant AND project_id=:project ORDER BY project_sequence"""),
                {"tenant": a.tenant_id, "project": project},
            )
            grant, revoke = rows.all()
            assert (grant.kind, grant.project_sequence, grant.actor_id) == ("grant", 1, actor)
            assert grant.customer_authorization_ref is not None and grant.decided_at
            assert (revoke.kind, revoke.project_sequence, revoke.actor_id) == ("revoke", 2, actor)
            assert revoke.reason == "customer_withdrew" and revoke.decided_at >= grant.decided_at
    finally:
        await engine.dispose()


async def test_n3_and_legacy_real_graph_send_only_n2_over_intercepted_anthropic_sdk(monkeypatch):
    from anthropic import Anthropic

    import src.core.ai.tools as tools_package
    from src.analysis.adapters.ai.anthropic_client import AIService
    from src.analysis.adapters.ai.tools.risk_extraction_tool import RiskExtractionTool
    from src.analysis.adapters.graph import nodes
    from src.analysis.adapters.graph.nodes_extended import pii_anonymizer_node
    from src.core.ai.anthropic_wrapper import AnthropicWrapper

    a, project, engine = await _prepare()
    raw_contact = "person@synthetic.example"
    original = (
        f"Project contact: {raw_contact}. The contractor will maintain the delivery schedule."
    )
    try:
        state, sessions = await prepare_document_state(monkeypatch, a, project, engine, original)
        state.update(messages=[], node_results=[])
        await pii_anonymizer_node(state)
        assert raw_contact not in state["anonymized_text"]
        monkeypatch.setenv("C2PRO_TEST_LIGHT", "1")
        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_LEGACY_AI_ESCROW", raising=False)
        monkeypatch.delenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", raising=False)
        monkeypatch.delenv(guard.ATTESTATIONS, raising=False)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.setattr(
            "src.analysis.adapters.ai.anthropic_client.get_session_with_tenant", sessions
        )
        calls = []

        def wire(request):
            payload = json.loads(request.content)
            assert str(request.url) == "https://api.anthropic.com/v1/messages"
            assert request.headers["x-api-key"] == _KEY
            assert raw_contact not in request.content.decode()
            assert "maintain the delivery schedule" in request.content.decode()
            calls.append(payload)
            result = {"doc_type": "contract"} if len(calls) == 1 else {"risks": []}
            return httpx.Response(
                200,
                json={
                    "id": "msg_synthetic",
                    "type": "message",
                    "role": "assistant",
                    "model": payload["model"],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "usage": {"input_tokens": 100, "output_tokens": 12},
                },
            )

        with httpx.Client(transport=httpx.MockTransport(wire), trust_env=False) as transport:
            with Anthropic(api_key=_KEY, http_client=transport) as sdk:
                wrapper = AnthropicWrapper(
                    api_key=_KEY, enable_cache=False, enable_retry=False, max_tokens_limit=4096
                )
                wrapper.llm_client.client.close()
                wrapper.llm_client.client = sdk
                monkeypatch.setattr(
                    nodes,
                    "get_ai_service",
                    lambda tenant: AIService(wrapper=wrapper, tenant_id=tenant),
                )
                monkeypatch.setattr(
                    tools_package,
                    "get_tool",
                    lambda *_a, **_k: RiskExtractionTool(anthropic_wrapper=wrapper),
                )

                async def unused_error_store(*_args):
                    pass

                monkeypatch.setattr(nodes, "_persist_node_error", unused_error_store)
                with bound_authority(a):
                    pre_n3 = await nodes.router_node(state | {"doc_type": None, "messages": []})
                    pre_n4 = await nodes.risk_extractor_node(
                        state | {"doc_type": "contract", "messages": []}
                    )
                    assert not calls
                    assert (
                        pre_n3["analysis_blocker_code"]
                        == pre_n4["analysis_blocker_code"]
                        == "DOCUMENT_AI_EGRESS_BLOCKED"
                    )
                    monkeypatch.setenv(guard.CORPUS, json.dumps([_BLOB]))
                    result = await nodes.router_node(state | {"doc_type": None, "messages": []})
                    assert result["doc_type"] == "contract"
                    legacy = await nodes.risk_extractor_node(
                        state | {"doc_type": "contract", "messages": []}
                    )
                    assert legacy["risk_extraction_outcome"] == "NO_FINDINGS_UNASSESSED"
                assert len(calls) == 2
    finally:
        await engine.dispose()


async def test_project_ai_audit_and_admin_tables_enforce_tenant_rls(monkeypatch):
    """Exercise tenant RLS with an actual NOBYPASSRLS role."""
    first, project, engine = await _prepare()
    other, _, other_engine = await _prepare()
    actor = uuid4()
    reader = f"n2_test_reader_{uuid4().hex}"
    table_names = (
        "project_ai_admin_assignments",
        "project_ai_authorization_events",
        "project_ai_customer_authorizations",
    )
    try:
        _, tenant_session = await prepare_document_state(monkeypatch, first, project, engine)
        async with tenant_session(first.tenant_id) as session:
            await session.execute(
                text(
                    "INSERT INTO public.users (id,tenant_id,email,role) VALUES (:actor,:tenant,:email,'user')"
                ),
                {"actor": actor, "tenant": first.tenant_id, "email": f"{actor}@example.test"},
            )
            await session.execute(
                text(
                    "INSERT INTO public.project_ai_admin_assignments VALUES (:tenant,:project,:actor)"
                ),
                {"actor": actor, "tenant": first.tenant_id, "project": project},
            )
            reference = await _register_verified_customer_evidence(
                session,
                tenant=first.tenant_id,
                project=project,
            )
            await ProjectAiAuthorization(session).record(
                tenant=first.tenant_id,
                project=project,
                actor=actor,
                customer_authorization_ref=reference,
            )
            await session.execute(text(f"CREATE ROLE {reader} NOLOGIN NOBYPASSRLS"))
            await session.execute(
                text(f"GRANT INSERT ON public.project_ai_customer_authorizations TO {reader}")
            )
            for table in table_names:
                await session.execute(text(f"GRANT SELECT ON public.{table} TO {reader}"))
        try:
            from sqlalchemy.exc import DBAPIError

            with pytest.raises(DBAPIError) as denied:
                async with tenant_session(first.tenant_id) as session:
                    await session.execute(text(f"SET LOCAL ROLE {reader}"))
                    await _register_verified_customer_evidence(
                        session, tenant=first.tenant_id, project=project
                    )
            assert denied.value.orig.sqlstate == "42501"
            async with tenant_session(other.tenant_id) as session:
                await session.execute(text(f"SET LOCAL ROLE {reader}"))
                for table in table_names:
                    assert await session.scalar(text(f"SELECT count(*) FROM public.{table}")) == 0
            async with tenant_session(first.tenant_id) as session:
                await session.execute(text(f"SET LOCAL ROLE {reader}"))
                for table in table_names:
                    assert await session.scalar(text(f"SELECT count(*) FROM public.{table}")) == 1
        finally:
            async with tenant_session(first.tenant_id) as session:
                for table in table_names:
                    await session.execute(text(f"REVOKE ALL ON public.{table} FROM {reader}"))
                await session.execute(text(f"DROP ROLE {reader}"))
    finally:
        await engine.dispose()
        await other_engine.dispose()


@pytest.mark.parametrize("basis", ["consent", "no_consent", "synthetic_inventory", "local"])
async def test_rag_embedding_wire_uses_project_consent_or_verified_corpus(monkeypatch, basis):
    from unittest.mock import AsyncMock

    from src.core.ai.document_egress_policy import OPENAI_EMBEDDINGS
    from src.documents.adapters.rag import rag_service as rag

    authority, project, engine = await _prepare()
    client_factory = httpx.AsyncClient
    outgoing = []
    replace_chunks = AsyncMock()

    async def send(request):
        outgoing.append(request)
        return httpx.Response(200, json={"data": [{"embedding": [0.0] * rag.EMBEDDING_DIMENSION}]})

    def offline_client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return client_factory(transport=httpx.MockTransport(send), **kwargs)

    try:
        _, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        monkeypatch.setattr(rag.httpx, "AsyncClient", offline_client)
        monkeypatch.setattr(rag, "_replace_chunks", replace_chunks)
        monkeypatch.setattr(rag.settings, "embeddings_mock", False)
        monkeypatch.setattr(rag.settings, "rag_embeddings_local", basis == "local")
        if basis == "local":
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            monkeypatch.setattr(rag.settings, "openai_api_key", None)
        else:
            monkeypatch.setenv("OPENAI_API_KEY", _KEY)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.delenv(guard.ATTESTATIONS, raising=False)
        if basis == "consent":
            actor = uuid4()
            async with tenant_session(authority.tenant_id) as session:
                await session.execute(
                    text("INSERT INTO public.users (id,tenant_id,email,role) VALUES (:a,:t,:mail,'user')"),
                    {"a": actor, "t": authority.tenant_id, "mail": f"{actor}@example.test"},
                )
                await session.execute(
                    text("INSERT INTO public.project_ai_admin_assignments VALUES (:t,:p,:a)"),
                    {"t": authority.tenant_id, "p": project, "a": actor},
                )
                customer_ref = await _register_verified_customer_evidence(
                    session, tenant=authority.tenant_id, project=project,
                )
                await ProjectAiAuthorization(session).record(
                    tenant=authority.tenant_id, project=project, actor=actor,
                    customer_authorization_ref=customer_ref,
                )
            monkeypatch.setenv(guard.ATTESTATIONS, json.dumps({"rag_embeddings": {
                "provider": "openai", "endpoint": OPENAI_EMBEDDINGS, "models": [rag.EMBEDDING_MODEL],
                "credential_sha256": sha256(_KEY.encode()).hexdigest(), "agreement_ref": "TEST-DPA",
                "no_training": True, "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "TEST-ZERO"},
                "expires_at": "2099-12-31T00:00:00Z",
            }}))
        elif basis == "synthetic_inventory":
            monkeypatch.setenv(guard.CORPUS, json.dumps([_BLOB]))

        async with tenant_session(authority.tenant_id) as session:
            service = rag.RagService(session)
            args = {
                "tenant_id": authority.tenant_id, "project_id": project, "document_id": authority.document_id,
                "text_content": "Synthetic contract contact: matcher@example.test",
                "metadata": {"is_synthetic": True},
                "verified_source": guard.RagRevisionSource(
                    authority.document_id, authority.revision_id, _BLOB,
                    parsed_from_verified_corpus=basis == "synthetic_inventory",
                ),
            }
            if basis == "no_consent":
                with pytest.raises(EgressBlocked):
                    await service.ingest_document(**args)
                replace_chunks.assert_not_awaited()
                assert outgoing == []
                return
            if basis == "synthetic_inventory":
                with pytest.raises(EgressBlocked):
                    await service.ingest_document(**(args | {"verified_source": guard.RagRevisionSource(
                        authority.document_id, authority.revision_id, _BLOB,
                    )}))
                with pytest.raises(EgressBlocked):
                    await service.ingest_document(**(args | {"verified_source": None}))
                with pytest.raises(EgressBlocked):
                    await rag.embed_project_rag_query(
                        ["Question about documents"], tenant_id=authority.tenant_id, project_id=project,
                    )
                assert outgoing == []
            if basis == "local":
                args["verified_source"] = None
            assert await service.ingest_document(**args) == 1
            replace_chunks.assert_awaited_once()
            sent_rows = replace_chunks.await_args.kwargs["rows"]
            assert "matcher@example.test" in sent_rows[0]["content"]
            if basis == "local":
                assert outgoing == []
                assert json.loads(sent_rows[0]["metadata"])["embedding_model"] == rag.LOCAL_EMBEDDING_MODEL
                assert len(await rag._embed_texts(["A local vector"])) == 1
            else:
                assert len(outgoing) == 1 and str(outgoing[0].url) == OPENAI_EMBEDDINGS
                payload = json.loads(outgoing[0].content)
                assert "matcher@example.test" not in payload["input"][0]
                assert set(payload) == {"model", "input"}
    finally:
        await engine.dispose()


async def test_rag_query_checks_its_project_and_live_customer_record(monkeypatch):
    from src.core.ai.document_egress_policy import OPENAI_EMBEDDINGS
    from src.documents.adapters.rag import rag_service as rag
    from src.modules.decision_intelligence.runtime import _default_embed_fn

    authority, project, engine = await _prepare()
    tenant, other_project, actor = authority.tenant_id, uuid4(), uuid4()
    captured = []
    factory = httpx.AsyncClient

    async def send(request):
        captured.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"data": [{"embedding": [0.5] * rag.EMBEDDING_DIMENSION}]})

    try:
        _, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        monkeypatch.setenv("OPENAI_API_KEY", _KEY)
        monkeypatch.setenv(guard.CORPUS, json.dumps([_BLOB]))
        monkeypatch.setattr(rag.settings, "embeddings_mock", False)
        monkeypatch.setattr(rag.settings, "rag_embeddings_local", False)
        monkeypatch.setattr(rag.httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(send), **kw))
        monkeypatch.setenv(guard.ATTESTATIONS, json.dumps({"rag_embeddings": {
            "provider": "openai", "endpoint": OPENAI_EMBEDDINGS, "models": [rag.EMBEDDING_MODEL],
            "credential_sha256": sha256(_KEY.encode()).hexdigest(), "agreement_ref": "TEST-DPA",
            "no_training": True, "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "TEST-ZERO"},
            "expires_at": "2099-12-31T00:00:00Z",
        }}))
        async with tenant_session(tenant) as session:
            await session.execute(text("""
                INSERT INTO public.projects (id,tenant_id,name,project_type,status)
                VALUES (:p,:t,'other fixture project','construction','active')
            """), {"p": other_project, "t": tenant})
            await session.execute(
                text("INSERT INTO public.users (id,tenant_id,email,role) VALUES (:a,:t,:mail,'user')"),
                {"a": actor, "t": tenant, "mail": f"{actor}@example.test"},
            )
            await session.execute(
                text("INSERT INTO public.project_ai_admin_assignments VALUES (:t,:p,:a)"),
                {"t": tenant, "p": project, "a": actor},
            )
            reference = await _register_verified_customer_evidence(session, tenant=tenant, project=project)
            await ProjectAiAuthorization(session).record(
                tenant=tenant, project=project, actor=actor, customer_authorization_ref=reference,
            )
        question = ["Who is contact target@example.test?"]
        embed = _default_embed_fn()
        with pytest.raises(EgressBlocked):
            await embed(question, tenant, other_project)
        with pytest.raises(EgressBlocked):
            await embed(question, uuid4(), project)
        assert captured == []
        assert (await embed(question, tenant, project))[0][0] == 0.5
        assert len(captured) == 1 and captured[0][0] == OPENAI_EMBEDDINGS
        assert "target@example.test" not in captured[0][1]["input"][0]
        async with tenant_session(tenant) as session:
            await session.execute(text("""
                UPDATE public.project_ai_customer_authorizations SET revoked_at=clock_timestamp()
                WHERE tenant_id=:t AND project_id=:p AND id=:r
            """), {"t": tenant, "p": project, "r": reference})
        with pytest.raises(EgressBlocked):
            await rag.embed_project_rag_query(question, tenant_id=tenant, project_id=project)
        assert len(captured) == 1
    finally:
        await engine.dispose()


async def test_rag_answer_requires_its_own_recipient_attestation_before_sending_context(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from anthropic import Anthropic

    from src.core.ai.anthropic_wrapper import AnthropicWrapper
    from src.documents.adapters.rag import rag_service as rag
    from src.documents.application.dtos import RetrievedChunk

    authority, project, engine = await _prepare()
    tenant, actor = authority.tenant_id, uuid4()
    endpoint = "https://api.anthropic.com/v1/messages"
    actual = []
    quote = "The warranty begins after provisional acceptance. Contact billing@example.test."

    def intercepted(request):
        body = json.loads(request.content)
        actual.append((str(request.url), body))
        return httpx.Response(200, json={
            "id": "msg_synthetic_rag", "type": "message", "role": "assistant",
            "model": body["model"], "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": "Empieza tras la recepción provisional."}],
            "usage": {"input_tokens": 100, "output_tokens": 14},
        })

    try:
        _, sessions = await prepare_document_state(monkeypatch, authority, project, engine)
        async with sessions(tenant) as session:
            await session.execute(
                text("INSERT INTO public.users (id,tenant_id,email,role) VALUES (:a,:t,:mail,'user')"),
                {"a": actor, "t": tenant, "mail": f"{actor}@example.test"},
            )
            await session.execute(
                text("INSERT INTO public.project_ai_admin_assignments VALUES (:t,:p,:a)"),
                {"t": tenant, "p": project, "a": actor},
            )
            reference = await _register_verified_customer_evidence(session, tenant=tenant, project=project)
            await ProjectAiAuthorization(session).record(
                tenant=tenant, project=project, actor=actor, customer_authorization_ref=reference,
            )
        monkeypatch.delenv(guard.ATTESTATIONS, raising=False)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.setattr(rag.settings, "rag_embeddings_local", False)
        monkeypatch.setattr(rag, "embed_project_rag_query", AsyncMock(return_value=[[0.5]]))
        monkeypatch.setattr(rag, "_retrieve_chunks", AsyncMock(return_value=[
            RetrievedChunk(content=quote, metadata={}, similarity=1.0),
        ]))
        monkeypatch.setattr(rag, "_project_exists_in_tenant", AsyncMock(return_value=True))
        monkeypatch.setenv("C2PRO_TEST_LIGHT", "1")
        monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
        monkeypatch.delenv("C2PRO_DIRECT_FALLBACK_ENABLED", raising=False)
        with httpx.Client(transport=httpx.MockTransport(intercepted), trust_env=False) as http:
            with Anthropic(api_key=_KEY, http_client=http) as sdk:
                wrapper = AnthropicWrapper(api_key=_KEY, enable_cache=False, enable_retry=False)
                wrapper.llm_client.client.close()
                wrapper.llm_client.client = sdk
                monkeypatch.setattr(rag, "get_anthropic_wrapper", lambda: wrapper)
                args = {"tenant_id": tenant, "project_id": project, "question": "When does the warranty start?"}
                service = rag.RagService(SimpleNamespace())
                blocked = await service.answer_question(**args)
                assert blocked.sources and not actual
                model = wrapper.model_router.select_model_with_budget_mode(
                    task_type=rag.AITaskType.COMPLEX_EXTRACTION,
                    low_budget_mode=False, input_token_estimate=100,
                ).name
                monkeypatch.setenv(guard.ATTESTATIONS, json.dumps({"rag_answer": {
                    "provider": "anthropic", "endpoint": endpoint, "models": [model],
                    "credential_sha256": sha256(_KEY.encode()).hexdigest(), "agreement_ref": "TEST-DPA",
                    "no_training": True, "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "TEST-ZERO"},
                    "expires_at": "2099-12-31T00:00:00Z",
                }}))
                delivered = await service.answer_question(**args)
                assert delivered.answer == "Empieza tras la recepción provisional."
                assert len(actual) == 1 and actual[0][0] == endpoint
                assert "provisional acceptance" in str(actual[0][1])
                assert "billing@example.test" not in str(actual[0][1])
    finally:
        await engine.dispose()
