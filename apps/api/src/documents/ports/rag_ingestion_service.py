"""
RAG Ingestion Service Interface (Port).
Defines the contract for ingesting document chunks into a RAG system.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from src.core.json_types import JsonDict
from src.documents.domain.models import Document


class RagIngestionOutcome(StrEnum):
    """What actually happened, in terms the caller can act on.

    Ingestion used to return ``None`` whether it embedded a hundred chunks, hit
    an unconfigured provider, or found nothing to embed. Those are different
    facts with different consequences, so they are different values here.
    """

    INGESTED = "ingested"
    """Chunks were embedded and persisted."""

    NOT_REQUIRED = "not_required"
    """The document carried no embeddable free text (e.g. schedule/budget)."""

    PROVIDER_UNAVAILABLE = "provider_unavailable"
    """Transient upstream failure. Retrying may succeed."""

    EGRESS_BLOCKED = "egress_blocked"
    """External indexing was denied by the document egress policy."""

    MISCONFIGURED = "misconfigured"
    """The provider is unusable as configured. Retrying will not help."""


_ATTENTION_OUTCOMES = frozenset(
    {RagIngestionOutcome.PROVIDER_UNAVAILABLE, RagIngestionOutcome.MISCONFIGURED,
     RagIngestionOutcome.EGRESS_BLOCKED}
)


@dataclass(frozen=True)
class RagIngestionResult:
    """Typed ingestion outcome.

    Deliberately carries no provider error text: upstream messages can embed
    credentials or internal hostnames, and this value travels toward callers
    and, indirectly, users. The raw error stays in the structured log.
    """

    outcome: RagIngestionOutcome
    chunks: int = 0

    @property
    def requires_attention(self) -> bool:
        """True when RAG did not complete for a document that needed it.

        This is the predicate that decides whether a document may be called
        ANALYZED: only a genuine ingestion or a document that never needed one
        can support that claim.
        """
        return self.outcome in _ATTENTION_OUTCOMES


class IRagIngestionService(ABC):
    @abstractmethod
    async def ingest_document_chunks(
        self,
        document: Document,
        parsed_payload: JsonDict,
        tenant_id: UUID,
        revision_id: UUID | None = None,
        verified_blob_sha: str | None = None,
        parsed_from_verified_corpus: bool = False,
    ) -> RagIngestionResult:
        """
        Ingests parsed document content into the RAG system.
        :param document: The domain Document entity.
        :param parsed_payload: The content parsed by the file parser.
        :param tenant_id: The ID of the current tenant.
        :param revision_id: The pinned revision the content was parsed from (C3a);
            stamped on every chunk so readers can serve only the trusted-current
            revision's chunks.
        :param verified_blob_sha: The storage-verified hash of the parsed revision, never upload metadata.
        :param parsed_from_verified_corpus: Set only by the server when parsing an exact verified snapshot.
        :returns: What happened, in a form the caller can branch on.
        """
        pass
