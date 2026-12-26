"""Admission doubles for unit tests that already replace the network transport."""

from contextlib import asynccontextmanager


def admit_mock_wrapper(monkeypatch):
    from src.core.ai import anthropic_wrapper

    monkeypatch.setattr(anthropic_wrapper, "require_document_egress_context", lambda: None)


@asynccontextmanager
async def _mock_wire(**_kwargs):
    yield None


def admit_mock_llm_sdk(monkeypatch):
    from src.core.ai import llm_client

    monkeypatch.setattr(llm_client, "require_document_egress_context", lambda: None)
    monkeypatch.setattr(llm_client, "document_wire_guard", _mock_wire)


def admit_mock_direct_http(monkeypatch):
    from src.core.ai import direct_provider_fallback

    monkeypatch.setattr(direct_provider_fallback, "document_wire_guard", _mock_wire)
