"""TS-SEC-AI-EGRESS-001: fenced source, project consent and final provider dispatch."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.core.ai.document_egress_policy import (
    EgressBlocked,
    EgressPath,
    authorize_wire,
    is_corpus_revision,
    require_usable_attestation,
)
from src.core.database import get_session_with_tenant
from src.core.processing_authority import (
    ProcessingAuthority,
    ProcessingAuthorityLost,
    ProcessingStage,
    current_authority,
    verify_under_document_lock,
)

logger = structlog.get_logger()
ATTESTATIONS = "C2PRO_GRAPH_AI_PROCESSOR_ATTESTATIONS"
CORPUS = "C2PRO_GRAPH_AI_SYNTHETIC_CORPUS_SHA256"


@dataclass(frozen=True, slots=True)
class _Disclosure:
    authority: ProcessingAuthority
    project_id: UUID
    parsed_sha: str
    blob_sha: str
    path: EgressPath


_scope: ContextVar[_Disclosure | None] = ContextVar("document_egress_disclosure", default=None)


def has_document_egress_scope() -> bool:
    return _scope.get() is not None


def _bound_disclosure(state: Mapping[str, Any], path: EgressPath) -> _Disclosure:
    from src.documents.application.n4_source_identity import is_n4_source_identity_valid

    authority = current_authority()
    raw = state.get("document_text")
    projected = state.get("anonymized_text")
    if (
        authority is None
        or authority.stage is not ProcessingStage.ANALYSIS
        or authority.revision_id is None
        or state.get("pii_anonymization_complete") is not True
        or not isinstance(raw, str)
        or not isinstance(projected, str)
        or not projected.strip()
        or not is_n4_source_identity_valid(state, parsed_text=raw)
    ):
        raise EgressBlocked()
    try:
        tenant, project, doc, rev = (
            UUID(state[key])
            for key in ("tenant_id", "project_id", "document_id", "document_revision_id")
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise EgressBlocked() from None
    if (authority.tenant_id, authority.document_id, authority.revision_id) != (tenant, doc, rev):
        raise EgressBlocked()
    source = state["n4_source_identity"]
    return _Disclosure(authority, project, source["parsed_text_sha256"], source["blob_hash"], path)


async def _projection_verified(state: Mapping[str, Any]) -> None:
    from src.anonymizer.application.anonymization_service import (
        AnonymizationConfig,
        AnonymizationService,
        AnonymizationStrategy,
    )
    from src.anonymizer.domain.pii_detector_service import PiiDetectorService, PiiType

    canonical = await AnonymizationService(PiiDetectorService()).anonymize(
        state["document_text"],
        AnonymizationConfig(strategies=dict.fromkeys(PiiType, AnonymizationStrategy.REDACT)),
    )
    # In particular an old checkpoint cannot retain its old N2 projection when
    # the active detector is stricter. Retry through the graph, not raw text.
    if canonical != state["anonymized_text"]:
        raise EgressBlocked()


@asynccontextmanager
async def _locked_disclosure(scope: _Disclosure) -> AsyncIterator[tuple[bool, bool]]:
    auth = scope.authority
    if current_authority() != auth:
        raise EgressBlocked()
    values = {
        "tenant": auth.tenant_id,
        "project": scope.project_id,
        "document": auth.document_id,
        "revision": auth.revision_id,
        "parsed": scope.parsed_sha,
        "blob": scope.blob_sha,
    }
    try:
        async with get_session_with_tenant(auth.tenant_id) as session:
            await session.execute(text("SET LOCAL lock_timeout = '2500ms'"))
            # Shared with every new dispatch, mutually exclusive with a project
            # authorization event. NOWAIT makes racing operations deny/retry.
            project = await session.scalar(
                text("""
                SELECT id FROM public.projects WHERE tenant_id=:tenant AND id=:project FOR SHARE NOWAIT
            """),
                values,
            )
            if project is None:
                raise EgressBlocked()
            blob = await session.scalar(
                text("""
                SELECT btrim(r.blob_hash)
                FROM public.document_revisions r JOIN public.documents d
                  ON d.tenant_id=r.tenant_id AND d.id=r.document_id AND d.project_id=r.project_id
                WHERE r.tenant_id=:tenant AND r.project_id=:project AND r.document_id=:document
                  AND r.revision_id=:revision AND r.valid_to IS NULL AND r.blob_hash=:blob
                  AND d.document_metadata->>'parsed_text_revision_id'=CAST(:revision AS text)
                  AND (d.document_metadata->'n12_parsed_text_sha256_by_revision')->>CAST(:revision AS text)=:parsed
                FOR SHARE OF d,r NOWAIT
            """),
                values,
            )
            if blob is None:
                raise EgressBlocked()
            await verify_under_document_lock(session, auth)
            synthetic = is_corpus_revision(blob_hash=blob, operator_json=os.getenv(CORPUS))
            enabled = (
                not synthetic
                and await session.scalar(
                    text("""
                SELECT kind FROM public.project_ai_authorization_events
                WHERE tenant_id=:tenant AND project_id=:project ORDER BY project_sequence DESC LIMIT 1
            """),
                    values,
                )
                == "grant"
            )
            if not synthetic:
                if not enabled:
                    raise EgressBlocked()
                require_usable_attestation(scope.path, os.getenv(ATTESTATIONS), datetime.now(UTC))
            yield synthetic, enabled
    except (SQLAlchemyError, ProcessingAuthorityLost):
        raise EgressBlocked() from None


@asynccontextmanager
async def bind_document_egress(state: Mapping[str, Any], path: EgressPath) -> AsyncIterator[None]:
    """Do not begin AI orchestration without a pinned projection and a live basis."""
    scope = _bound_disclosure(state, path)
    await _projection_verified(state)
    async with _locked_disclosure(scope):
        pass
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


@asynccontextmanager
async def document_wire_guard(
    *,
    endpoint: str,
    model: str,
    credential: str,
    store: bool | None = None,
) -> AsyncIterator[None]:
    """Repeat revocation/recipient checks immediately before sending bytes.

    Anthropic continuations hold the same lock, so revocation cannot commit
    between their sends. The non-document transport use cases keep their own
    authority and are not granted anything by this context manager.
    """
    scope = _scope.get()
    if scope is None:
        yield
        return
    async with _locked_disclosure(scope) as (synthetic, consent):
        basis = authorize_wire(
            path=scope.path,
            synthetic=synthetic,
            consent_enabled=consent,
            attestation_json=os.getenv(ATTESTATIONS),
            endpoint=endpoint,
            model=model,
            credential=credential,
            store=store,
            now=datetime.now(UTC),
        )
        logger.info(
            "document_ai_dispatch_authorized",
            tenant_id=str(scope.authority.tenant_id),
            project_id=str(scope.project_id),
            path=scope.path.value,
            basis=basis.value,
        )
        yield
