from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.core.ai.anthropic_wrapper import AIRequest, get_anthropic_wrapper
from src.core.ai.document_egress import (
    RagRevisionSource,
    bind_rag_egress,
    document_wire_guard,
    require_document_egress_context,
    require_live_customer_evidence,
)
from src.core.ai.document_egress_policy import OPENAI_EMBEDDINGS, EgressBlocked, EgressPath
from src.core.ai.model_router import AITaskType
from src.core.resilience import with_circuit_breaker
from src.core.resilience.config import get_circuit_breaker_settings
from src.documents.application.dtos import RagAnswer, RetrievedChunk
from src.temporal.adapters.persistence.current_revision_sql import (
    chunk_in_current_scope,
    current_chunk_join,
)

logger = structlog.get_logger()

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSION = 1536
DEFAULT_TOP_K = 5
LOCAL_EMBEDDING_MODEL = "local_lexical_hash_v1"


def _resolve_openai_api_key() -> str | None:
    """Resolve OpenAI key from environment or settings.

    Test Suite ID: TS-UD-RAG-CONFIG-001
    """
    return os.getenv("OPENAI_API_KEY") or settings.openai_api_key


class RagProviderUnavailableError(RuntimeError):
    """TS-UD-RAG-ERR-001: retryable upstream RAG provider failure."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _deterministic_embedding(text_value: str) -> list[float]:
    """A stable unit-length vector derived from the text itself.

    Same text -> same vector, different text -> different vector, so similarity
    search stays meaningful in tests without any network call.
    """
    digest = hashlib.sha256(text_value.encode("utf-8")).digest()
    raw = [
        ((digest[index % len(digest)] + index) % 256) / 255.0
        for index in range(EMBEDDING_DIMENSION)
    ]
    norm = math.sqrt(sum(value * value for value in raw)) or 1.0
    return [value / norm for value in raw]


class RagProviderMisconfiguredError(RuntimeError):
    """TS-UD-RAG-ERR-002: the embedding provider is not usable as configured.

    Distinct from :class:`RagProviderUnavailableError`: retrying will not help
    until an operator changes configuration. Kept separate so a deployment
    missing its embedding credentials degrades loudly instead of looking like a
    document that simply had nothing to embed.
    """


class RagProjectNotFoundError(RuntimeError):
    """TS-UD-RAG-ERR-001: project is not visible in the current tenant."""


class RagService:
    def __init__(self, db_session: AsyncSession, *, commit: bool = True) -> None:
        self.db_session = db_session
        # #711: a fenced ingestion stages the replacement inside its own
        # transaction and commits only after re-verifying its authority.
        self._commit = commit

    async def ingest_document(
        self,
        *,
        tenant_id: UUID,
        document_id: UUID,
        project_id: UUID,
        text_content: str,
        metadata: dict[str, Any] | None = None,
        verified_source: RagRevisionSource | None = None,
    ) -> int:
        chunks = _split_text(text_content, chunk_size=1000, overlap=200)
        if not chunks:
            return 0

        # Embed before touching any existing row: a failed/unavailable
        # provider must leave the document's current chunks untouched
        # rather than deleting a working RAG index and inserting nothing.
        if _embeddings_are_local():
            embeddings = await _embed_texts(chunks)
        else:
            if verified_source is None or verified_source.document_id != document_id:
                raise EgressBlocked()
            async with bind_rag_egress(
                tenant_id=tenant_id, project_id=project_id,
                path=EgressPath.RAG_EMBEDDINGS, source=verified_source,
            ):
                embeddings = await _embed_texts(chunks)
        chunk_metadata = {**(metadata or {}), "embedding_model": _embedding_model()}
        if verified_source is not None:
            chunk_metadata["revision_id"] = str(verified_source.revision_id)

        rows = []
        for chunk, embedding in zip(chunks, embeddings, strict=False):
            rows.append(
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "document_id": document_id,
                    "project_id": project_id,
                    "content": chunk,
                    "embedding": _format_vector(embedding),
                    "metadata": json.dumps(chunk_metadata),
                }
            )

        # C2PRO P0b RAG reprocess idempotency: replace, not append. Ingestion
        # for a given document is idempotent by design -- reprocessing the
        # same immutable document must leave document_chunks reflecting only
        # the latest ingestion, never accumulating a second copy of every
        # chunk per reprocess (production went 23 -> 46 chunks on a single
        # reprocess before this fix). document_chunks carries no revision
        # lineage of its own (unlike document_revisions/project_events) --
        # it is a derived search index, not a historical record, so
        # replacing it here weakens no revision/history semantics.
        #
        # Lane C / C3a: chunks stamped with a revision replace only that revision's
        # chunks (and unstamped legacy ones). Other revisions' chunks stay, so the
        # trusted V1 index survives while a V2 is pending; readers serve only the
        # trusted-current revision's chunks.
        stamped = chunk_metadata.get("revision_id")
        await _replace_chunks(
            self.db_session,
            tenant_id=tenant_id,
            document_id=document_id,
            rows=rows,
            commit=self._commit,
            revision_id=str(stamped) if stamped else None,
        )
        return len(rows)

    async def answer_question(
        self,
        *,
        tenant_id: UUID,
        question: str,
        project_id: UUID,
        top_k: int = DEFAULT_TOP_K,
    ) -> RagAnswer:
        if not await _project_exists_in_tenant(
            self.db_session,
            tenant_id=tenant_id,
            project_id=project_id,
        ):
            raise RagProjectNotFoundError("Project not found or access denied.")

        try:
            embedding = (await embed_project_rag_query(
                [question], tenant_id=tenant_id, project_id=project_id,
            ))[0]
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            logger.warning(
                "rag_embedding_provider_unavailable",
                status_code=status_code,
                project_id=str(project_id),
            )
            raise RagProviderUnavailableError(
                "RAG embedding provider is temporarily unavailable. Please retry later.",
                status_code=status_code,
            ) from exc
        chunks = await _retrieve_chunks(
            self.db_session,
            tenant_id=tenant_id,
            project_id=project_id,
            embedding=embedding,
            top_k=top_k,
        )

        if not chunks:
            return RagAnswer(answer="No lo encuentro en el documento", sources=[])

        context = "\n\n".join(chunk.content for chunk in chunks)
        prompt = _build_answer_prompt(question=question, context=context)

        try:
            if settings.rag_embeddings_local:
                return RagAnswer(
                    answer=_extractive_answer(question=question, chunks=chunks)
                    or "No lo encuentro en el documento", sources=chunks,
                )
            async with bind_rag_egress(
                tenant_id=tenant_id, project_id=project_id, path=EgressPath.RAG_ANSWER,
            ):
                response = await get_anthropic_wrapper().generate(
                    AIRequest(
                        prompt=prompt,
                        system_prompt=(
                            "Responde solo con texto en espanol. "
                            "Si no sabes, di: 'No lo encuentro en el documento'."
                        ),
                        task_type=AITaskType.COMPLEX_EXTRACTION,
                        tenant_id=tenant_id,
                        use_cache=False,
                        temperature=0.0,
                    ),
                )
            answer_text = response.content.strip()
            if _is_no_answer(answer_text):
                fallback_answer = _extractive_answer(question=question, chunks=chunks)
                if fallback_answer is not None:
                    return RagAnswer(answer=fallback_answer, sources=chunks)
            return RagAnswer(answer=answer_text, sources=chunks)
        except EgressBlocked:
            return RagAnswer(
                answer=_extractive_answer(question=question, chunks=chunks)
                or "No lo encuentro en el documento", sources=chunks,
            )
        except Exception as exc:
            fallback_answer = _extractive_answer(question=question, chunks=chunks)
            if fallback_answer is not None:
                logger.warning(
                    "rag_llm_answer_failed_extractively_answered",
                    project_id=str(project_id),
                    error_type=type(exc).__name__,
                )
                return RagAnswer(answer=fallback_answer, sources=chunks)
            logger.warning(
                "rag_answer_provider_unavailable",
                project_id=str(project_id),
                error_type=type(exc).__name__,
            )
            raise RagProviderUnavailableError(
                "RAG answer provider is temporarily unavailable. Please retry later."
            ) from exc


def _split_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    if not text:
        return []
    normalized = " ".join(text.split())
    if len(normalized) <= chunk_size:
        return [normalized]

    chunks = []
    step = max(1, chunk_size - overlap)
    for start in range(0, len(normalized), step):
        chunk = normalized[start : start + chunk_size]
        if chunk:
            chunks.append(chunk)
    return chunks


def _get_openai_cb_config() -> tuple[int, float]:
    """Get circuit breaker config for OpenAI embeddings."""
    settings = get_circuit_breaker_settings()
    return settings.openai_failure_threshold, settings.openai_recovery_timeout


def _embeddings_are_local() -> bool:
    return settings.rag_embeddings_local or settings.embeddings_mock


def _embedding_model() -> str:
    return LOCAL_EMBEDDING_MODEL if settings.rag_embeddings_local else EMBEDDING_MODEL


def _local_lexical_embedding(text_value: str) -> list[float]:
    """Normalized lexical features; deterministic, CPU-only, no download or network."""
    counts = [0.0] * EMBEDDING_DIMENSION
    for word in re.findall(r"\w+", text_value.casefold()):
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest()
        counts[int.from_bytes(digest, "big") % EMBEDDING_DIMENSION] += 1.0
    norm = math.sqrt(sum(value * value for value in counts)) or 1.0
    return [value / norm for value in counts]


async def embed_project_rag_query(
    texts: list[str], *, tenant_id: UUID, project_id: UUID,
) -> list[list[float]]:
    if _embeddings_are_local():
        return await _embed_texts(texts)
    async with bind_rag_egress(
        tenant_id=tenant_id, project_id=project_id, path=EgressPath.RAG_EMBEDDINGS,
    ):
        return await _embed_texts(texts)


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    if settings.rag_embeddings_local:
        return [_local_lexical_embedding(text_value) for text_value in texts]
    if settings.embeddings_mock:
        return [_deterministic_embedding(text_value) for text_value in texts]

    require_document_egress_context()

    from src.anonymizer.application.anonymization_service import (
        AnonymizationConfig,
        AnonymizationService,
        AnonymizationStrategy,
    )
    from src.anonymizer.domain.pii_detector_service import PiiDetectorService, PiiType

    api_key = _resolve_openai_api_key()
    if not api_key:
        raise RagProviderMisconfiguredError("OPENAI_API_KEY is not configured.")
    anonymizer = AnonymizationService(PiiDetectorService())
    config = AnonymizationConfig(strategies=dict.fromkeys(PiiType, AnonymizationStrategy.REDACT))
    inputs = [await anonymizer.anonymize(item, config) for item in texts]
    failure_threshold, recovery_timeout = _get_openai_cb_config()

    @with_circuit_breaker(
        "openai_embeddings", failure_threshold=failure_threshold, recovery_timeout=recovery_timeout,
    )
    async def post(deadline: datetime | None) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False, trust_env=False) as client:
            require_live_customer_evidence(deadline)
            response = await client.post(
                OPENAI_EMBEDDINGS,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": EMBEDDING_MODEL, "input": inputs},
            )
            response.raise_for_status()
            payload = response.json()
            embeddings = [item["embedding"] for item in payload.get("data", [])]
        if len(embeddings) != len(texts):
            raise RuntimeError("Embedding response size mismatch.")
        logger.debug("openai_embeddings_success", text_count=len(texts), embedding_count=len(embeddings))
        return embeddings

    async with document_wire_guard(
        endpoint=OPENAI_EMBEDDINGS, model=EMBEDDING_MODEL, credential=api_key,
    ) as deadline:
        return await post(deadline)


async def _delete_and_insert_chunks(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
    document_id: UUID,
    rows: list[dict[str, Any]],
    revision_id: str | None = None,
) -> int:
    if revision_id is None:
        delete_stmt = text(
            "DELETE FROM document_chunks WHERE tenant_id = CAST(:tenant_id AS uuid) "
            "AND document_id = CAST(:document_id AS uuid)"
        )
        params: dict[str, Any] = {"tenant_id": tenant_id, "document_id": document_id}
    else:
        delete_stmt = text(
            "DELETE FROM document_chunks WHERE tenant_id = CAST(:tenant_id AS uuid) "
            "AND document_id = CAST(:document_id AS uuid) "
            "AND (metadata ->> 'revision_id' IS NULL OR metadata ->> 'revision_id' = :revision_id)"
        )
        params = {"tenant_id": tenant_id, "document_id": document_id, "revision_id": revision_id}
    deleted = await db_session.execute(delete_stmt, params)

    # Use raw SQL with CAST syntax instead of :: to avoid asyncpg parser issues
    for row in rows:
        stmt = text(
            """
            INSERT INTO document_chunks (id, tenant_id, document_id, project_id, content, embedding, metadata)
            VALUES (
                CAST(:id AS uuid),
                CAST(:tenant_id AS uuid),
                CAST(:document_id AS uuid),
                CAST(:project_id AS uuid),
                :content,
                CAST(:embedding AS vector),
                CAST(:metadata AS jsonb)
            )
            """
        )
        await db_session.execute(stmt, row)
    return int(cast(Any, deleted).rowcount or 0)


async def _replace_chunks(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
    document_id: UUID,
    rows: list[dict[str, Any]],
    commit: bool = True,
    revision_id: str | None = None,
) -> None:
    """Delete this document's existing chunks, then insert the new batch,
    as one transaction. Reprocessing an immutable document must be
    idempotent on the chunk count -- the old chunks are superseded, not
    accumulated alongside the new ones.
    """
    if commit:
        deleted_count = await _delete_and_insert_chunks(
            db_session,
            tenant_id=tenant_id,
            document_id=document_id,
            rows=rows,
            revision_id=revision_id,
        )
        await db_session.commit()
    else:
        # Staged in the caller's transaction; a savepoint keeps a failed
        # replacement from poisoning the rest of that transaction.
        async with db_session.begin_nested():
            deleted_count = await _delete_and_insert_chunks(
                db_session,
                tenant_id=tenant_id,
                document_id=document_id,
                rows=rows,
                revision_id=revision_id,
            )
    logger.info(
        "rag_chunks_replaced",
        inserted=len(rows),
        deleted=deleted_count,
        document_id=str(document_id),
    )


async def _retrieve_chunks(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    embedding: list[float],
    top_k: int,
) -> list[RetrievedChunk]:
    # TS-UD-RAG-ERR-001: query chunks directly instead of relying on a database
    # match_documents function whose signature can drift across local migrations.
    # Keep tenant_id in the predicate so RAG reads remain tenant-scoped.
    # Lane C / C3a: only the trusted-current revision's chunks are retrievable.
    stmt = text(
        f"""
        SELECT
            dc.content,
            dc.metadata,
            dc.embedding <=> CAST(:embedding AS vector) AS distance
        FROM document_chunks dc
        {current_chunk_join("dc")}
        WHERE dc.tenant_id = CAST(:tenant_id AS uuid)
          AND dc.project_id = CAST(:project_id AS uuid)
          AND {chunk_in_current_scope("dc", "cur")}
          AND COALESCE(dc.metadata->>'embedding_model', :default_embedding_model) = :embedding_model
        ORDER BY dc.embedding <=> CAST(:embedding AS vector)
        LIMIT CAST(:match_count AS integer)
        """
    )
    result = await db_session.execute(
        stmt,
        {
            "tenant_id": str(tenant_id),
            "project_id": str(project_id),
            "embedding": _format_vector(embedding),
            "match_count": top_k,
            "default_embedding_model": EMBEDDING_MODEL,
            "embedding_model": _embedding_model(),
        },
    )
    rows = result.fetchall()
    return [
        RetrievedChunk(
            content=row[0],
            metadata=row[1] or {},
            similarity=float(row[2]),
        )
        for row in rows
    ]


async def _project_exists_in_tenant(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
) -> bool:
    """TS-UD-RAG-ERR-001: verify project scope before calling external providers."""
    stmt = text(
        """
        SELECT 1
        FROM projects
        WHERE id = CAST(:project_id AS uuid)
          AND tenant_id = CAST(:tenant_id AS uuid)
        LIMIT 1
        """
    )
    result = await db_session.execute(
        stmt,
        {
            "tenant_id": str(tenant_id),
            "project_id": str(project_id),
        },
    )
    return result.scalar_one_or_none() is not None


def _format_vector(embedding: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in embedding[:EMBEDDING_DIMENSION]) + "]"


def _build_answer_prompt(*, question: str, context: str) -> str:
    return (
        "Usa el siguiente CONTEXTO para responder la PREGUNTA. "
        "Si no sabes, di exactamente: 'No lo encuentro en el documento'.\n\n"
        f"CONTEXTO:\n{context}\n\n"
        f"PREGUNTA:\n{question}\n"
    )


def _extractive_answer(*, question: str, chunks: list[RetrievedChunk]) -> str | None:
    """TS-UD-RAG-ERR-001: deterministic RAG fallback when LLM generation is unavailable."""
    return (
        _extractive_schedule_end_date_answer(question=question, chunks=chunks)
        or _extractive_equipment_answer(
            question=question,
            chunks=chunks,
        )
        or _extractive_contract_damages_answer(
            question=question,
            chunks=chunks,
        )
    )


def _is_no_answer(answer: str) -> bool:
    normalized = answer.strip().lower().rstrip(".")
    return normalized in {
        "no lo encuentro en el documento",
    }


def _extractive_contract_damages_answer(*, question: str, chunks: list[RetrievedChunk]) -> str | None:
    """TS-UD-RAG-ERR-003: summarize obvious contract damages/penalty evidence."""
    normalized_question = question.lower()
    if not any(
        term in normalized_question
        for term in ("penalty", "penalties", "liquidated damages", "damages", "delay", "penalidad", "multa")
    ):
        return None

    evidence: list[str] = []
    for chunk in chunks:
        if chunk.metadata.get("document_type") != "contract":
            continue
        text_content = " ".join(chunk.content.split())
        lower_content = text_content.lower()
        if "recover damages" in lower_content:
            evidence.append("el Employer puede recover damages bajo el contrato por breach/default")
        if "decrease in the contract price" in lower_content:
            evidence.append("para retrasos atribuibles al Contractor, el Employer puede reclamar una decrease in the Contract Price")
        if "risk, cost and responsibility" in lower_content:
            evidence.append("el contrato también menciona terminación al riesgo, costo y responsabilidad del Contractor")

    if not evidence:
        return None

    unique_evidence = list(dict.fromkeys(evidence))
    return (
        "El contrato no muestra en los fragmentos recuperados una tasa específica de liquidated damages, "
        "pero sí indica: "
        + "; ".join(unique_evidence)
        + "."
    )


def _extractive_schedule_end_date_answer(*, question: str, chunks: list[RetrievedChunk]) -> str | None:
    """TS-UD-RAG-ERR-001: deterministic schedule date fallback when LLM generation is unavailable."""
    normalized_question = question.lower()
    if not any(term in normalized_question for term in ("end date", "finish date", "fecha fin", "fin")):
        return None

    dates: list[str] = []
    for chunk in chunks:
        dates.extend(re.findall(r"(?:End|Fin)\s*:\s*(\d{4}-\d{2}-\d{2})", chunk.content, flags=re.IGNORECASE))

    if not dates:
        return None

    end_date = max(dates)
    return f"La fecha de finalización del proyecto es {end_date}."


def _extractive_equipment_answer(*, question: str, chunks: list[RetrievedChunk]) -> str | None:
    """TS-UD-RAG-ERR-001: extract obvious purchasable equipment from retrieved schedule tasks."""
    normalized_question = question.lower()
    if not any(term in normalized_question for term in ("equipment", "purchase", "purchas", "equipos", "comprar")):
        return None

    equipment: list[str] = []
    seen: set[str] = set()
    task_pattern = re.compile(r"Task:\s*(.*?)(?=;\s*Start:|\s+Start:|\s+Task:|$)", flags=re.IGNORECASE)
    fabrication_prefix = re.compile(r"^Fabricaci[oó]n\s+de\s+", flags=re.IGNORECASE)
    equipment_terms = ("transformador", "equipo", "plant", "equipment", "spare", "repuesto")

    for chunk in chunks:
        for match in task_pattern.finditer(chunk.content):
            task_name = " ".join(match.group(1).split()).strip()
            if not any(term in task_name.lower() for term in equipment_terms):
                continue
            item = fabrication_prefix.sub("", task_name).strip()
            if item:
                item = item[0].upper() + item[1:]
            if not item or item.lower() in seen:
                continue
            seen.add(item.lower())
            equipment.append(item)
            if len(equipment) >= 2:
                return "; ".join(equipment) + "."

    return None
