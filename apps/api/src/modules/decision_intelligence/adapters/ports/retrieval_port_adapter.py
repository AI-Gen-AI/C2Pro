"""Decision Intelligence retrieval port adapter.

Performs semantic retrieval against the shared ``document_chunks``
pgvector table using OpenAI embeddings, restricted to the caller's tenant
AND project, ordered by cosine distance, returning the top-k results as
``[{"text", "score"}]``.

SECURITY (P0): the application connects with a role that bypasses RLS, so
the tenant and project are bound in the SQL itself. Without both, the call
raises before any query runs: never a cross-tenant or cross-project read.

When embeddings or the database are unavailable, the adapter falls
back to a deterministic evidence stub so the decision flow can still
make progress.

Refers to Suite ID: TS-I13-E2E-REAL-001.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.ai.document_egress_policy import EgressBlocked
from src.documents.adapters.rag.rag_service import EMBEDDING_MODEL, _embedding_model
from src.temporal.adapters.persistence.current_revision_sql import (
    chunk_in_current_scope,
    current_chunk_join,
)

logger = structlog.get_logger()

_TOP_K = 5

SessionProvider = Callable[[], AbstractAsyncContextManager[AsyncSession]]
EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]
ScopedEmbedFn = Callable[[list[str], UUID, UUID], Awaitable[list[list[float]]]]


class RetrievalPortAdapter:
    """Real RetrievalPort implementation backed by pgvector."""

    def __init__(
        self,
        *,
        session_provider: SessionProvider,
        embed_fn: EmbedFn | None = None,
        scoped_embed_fn: ScopedEmbedFn | None = None,
        top_k: int = _TOP_K,
    ) -> None:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        self._session_provider = session_provider
        if (embed_fn is None) == (scoped_embed_fn is None):
            raise ValueError("provide exactly one embedding backend")
        self._embed_fn = embed_fn
        self._scoped_embed_fn = scoped_embed_fn
        self._top_k = top_k

    async def retrieve(
        self, query: str, *, tenant_id: UUID | None, project_id: UUID | None
    ) -> list[dict[str, Any]]:
        # An unscoped call is a caller error: refuse loudly, before any embedding or query, and
        # never answer it with placeholder evidence that could be published.
        if tenant_id is None or project_id is None:
            raise ValueError("decision-intelligence retrieval requires tenant_id and project_id")
        if not query:
            return self._fallback_evidence()

        try:
            if self._scoped_embed_fn is not None:
                embeddings = await self._scoped_embed_fn([query], tenant_id, project_id)
            elif self._embed_fn is not None:
                embeddings = await self._embed_fn([query])
            else:
                return []
        except EgressBlocked:
            return []
        except Exception as exc:
            logger.warning("di_retrieval_embed_failed", error_type=type(exc).__name__)
            return self._fallback_evidence()

        if not embeddings or not embeddings[0]:
            return self._fallback_evidence()

        vector_literal = _format_vector(embeddings[0])
        try:
            async with self._session_provider() as session:
                rows = await self._fetch_chunks(session, vector_literal, tenant_id, project_id)
        except Exception as exc:
            logger.warning("di_retrieval_db_failed", error_type=type(exc).__name__)
            return self._fallback_evidence()

        if not rows:
            return self._fallback_evidence()

        results: list[dict[str, Any]] = []
        for row in rows:
            content = str(row[0] or "").strip()
            if not content:
                continue
            distance = float(row[1]) if row[1] is not None else 1.0
            score = max(0.0, 1.0 - distance)
            results.append({"text": content, "score": round(score, 6)})
        return results or self._fallback_evidence()

    async def _fetch_chunks(
        self,
        session: AsyncSession,
        vector_literal: str,
        tenant_id: UUID,
        project_id: UUID,
    ) -> list[Any]:
        # Lane C / C3a: only each document's trusted-current revision is evidence.
        # P0: tenant AND project bound here -- RLS is bypassed by the application role.
        stmt = text(
            f"""
            SELECT dc.content, dc.embedding <-> CAST(:embedding AS vector) AS distance
            FROM document_chunks dc
            {current_chunk_join("dc")}
            WHERE dc.tenant_id = CAST(:tenant_id AS uuid)
              AND dc.project_id = CAST(:project_id AS uuid)
              AND {chunk_in_current_scope("dc", "cur")}
              AND COALESCE(dc.metadata->>'embedding_model', :default_embedding_model) = :embedding_model
            ORDER BY distance ASC
            LIMIT :top_k
            """
        )
        result = await session.execute(
            stmt,
            {
                "embedding": vector_literal,
                "top_k": self._top_k,
                "tenant_id": str(tenant_id),
                "project_id": str(project_id),
                "embedding_model": _embedding_model() if self._scoped_embed_fn else EMBEDDING_MODEL,
                "default_embedding_model": EMBEDDING_MODEL,
            },
        )
        return list(result.fetchall())

    @staticmethod
    def _fallback_evidence() -> list[dict[str, Any]]:
        return [
            {
                "text": "No semantic evidence available for query; using baseline evidence.",
                "score": 0.5,
            }
        ]


def _format_vector(embedding: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in embedding) + "]"
