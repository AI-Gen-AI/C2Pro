"""Coherence HTTP routes.

Refers to Test Suite ID: TASK-OPS-DOCFLOW-009.
"""

from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.adapters.persistence.tenant_repository import SqlAlchemyTenantRepository
from src.analysis.adapters.persistence.alert_repository import SqlAlchemyAlertRepository
from src.analysis.adapters.persistence.models import Alert as AlertORM
from src.analysis.adapters.persistence.models import Analysis
from src.analysis.application.dtos import AlertCreate
from src.analysis.domain.enums import AlertSeverity, AlertStatus, AlertType, AnalysisStatus
from src.coherence.adapters.persistence.models import CoherenceResultORM
from src.coherence.adapters.persistence.withheld_evaluation import (
    latest_withheld_evaluation,
    record_withheld_evaluation,
)
from src.coherence.application.disposition_review import build_scoring_snapshot
from src.coherence.domain.score_reasons import (
    CONTRACT_PENDING_APPROVAL,
    CONTRACT_REJECTED,
    NOT_EVALUATED,
)
from src.coherence.feature_flags import (
    coherence_canonical_canary_enabled_for_tenant,
    coherence_llm_crosscheck_enabled_for_tenant,
    coherence_v2_enabled_for_tenant,
)
from src.coherence.graph.nodes import v1_unassessed_reasons
from src.coherence.models import structured_source_refs
from src.coherence.services.alerts.generator import AlertGeneratorService
from src.coherence.structured_source_binding import (
    annotate_related_economic_alerts,
    resolve_alert_original_rows,
)
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session
from src.core.feature_flags.tenant_flags_service import TenantFlagsService
from src.core.middleware.feature_flags import require_feature
from src.core.security import security_scheme
from src.documents.adapters.persistence.models import DocumentORM
from src.projects.adapters.persistence.models import ProjectORM
from src.temporal.adapters.persistence.current_revision_sql import (
    chunk_in_current_scope,
    clause_in_current_scope,
    contract_input_in_current_scope,
    current_chunk_join,
    current_revision_lateral,
    parsed_text_in_current_scope,
)

# Import v0.3 graph evaluation
from .budget_clause_builder import build_budget_clauses
from .canonical.live_rescore import (
    CanonicalRescore,
    canonical_category_name,
    canonical_rescore,
)
from .domain.v2_constants import SCORE_VERSION_V1, SCORE_VERSION_V2
from .graph.graph import evaluate_coherence_async
from .graph.nodes import _build_category_breakdown
from .graph.state import EvaluationConfig
from .models import Clause, CoherenceResult, DashboardSummary, EnrichedCoherenceResult
from .schedule_clause_builder import build_schedule_clauses, load_schedule_planned_finish
from .scoring import ScoringService

# Coherence evaluate router — mounted with api_v1_prefix in main.py
logger = structlog.get_logger()


def get_flags_service(db: AsyncSession = Depends(get_session)) -> TenantFlagsService:
    """FastAPI dependency: per-request TenantFlagsService backed by the request DB session."""
    from src.config import get_settings  # local import — avoids circular dep

    return TenantFlagsService(
        tenant_repository=SqlAlchemyTenantRepository(db),
        settings=get_settings(),
    )


async def _v2_enabled_for(tenant_id: UUID, flags_service: TenantFlagsService | None) -> bool:
    """Resolve the per-tenant v2 flag, falling back to global settings when DI is unavailable.

    When the endpoint is called directly in tests (outside FastAPI's request cycle),
    ``flags_service`` is the unresolved ``Depends`` sentinel rather than a real service.
    The isinstance guard detects that case and falls back to the same global-settings
    lookup that the code used before TASK-COH-V2-CUTOVER-004.
    """
    if not isinstance(flags_service, TenantFlagsService):
        from src.config import get_settings

        return getattr(get_settings(), "coherence_v2_enabled", False)
    return await coherence_v2_enabled_for_tenant(tenant_id, flags_service=flags_service)

router = APIRouter(
    prefix="/coherence",
    tags=["Coherence Engine"],
    responses={404: {"description": "Not found"}},
    dependencies=[
        Depends(require_feature("feature_coherence_analysis")),
        Depends(security_scheme),
    ],
)

# Coherence dashboard router — mounted with api_v1_prefix in main.py
dashboard_router = APIRouter(
    prefix="/coherence/dashboard",
    tags=["Coherence Dashboard"],
    dependencies=[
        Depends(require_feature("feature_coherence_analysis")),
        Depends(security_scheme),
    ],
)

COHERENCE_CATEGORIES = ("SCOPE", "BUDGET", "QUALITY", "TECHNICAL", "LEGAL", "TIME")
COHERENCE_WEIGHTS = {
    "SCOPE": 0.20,
    "BUDGET": 0.20,
    "QUALITY": 0.15,
    "TECHNICAL": 0.15,
    "LEGAL": 0.15,
    "TIME": 0.15,
}


@dataclass(frozen=True)
class _CoherenceAlertReconciliation:
    """Durable Alert reconciliation truth for the current evaluation transaction."""

    finding_keys_by_alert_index: tuple[str, ...]
    records_by_finding_key: dict[str, Any]


def _normalize_utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class CoherenceEvaluateRequest(BaseModel):
    """Request model that accepts either project_id (to fetch from RAG) or clauses directly."""

    project_id: UUID | None = Field(
        None,
        description="Project ID to fetch document clauses from RAG. If provided, clauses are auto-fetched.",
    )
    analysis_id: str | None = Field(
        None,
        description="Optional analysis ID for context.",
    )
    clauses: list[Clause] | None = Field(
        None,
        description="Optional explicit clauses. If provided, project_id is ignored.",
    )
    max_chunks: int = Field(
        default=50,
        description="Maximum RAG chunks to fetch for clause extraction.",
    )
    low_budget_mode: bool = Field(
        default=True,
        description="Enable low-budget mode (skip LLM evaluators, default: True)",
    )
    include_rag_similarity: bool = Field(
        default=True,
        description="Enable RAG similarity detection (default: True)",
    )


def _empty_sub_scores() -> dict[str, float | None]:
    return dict.fromkeys(COHERENCE_CATEGORIES)


def _normalized_sub_scores(raw_scores: object) -> dict[str, float | None]:
    normalized = _empty_sub_scores()
    if not raw_scores or not isinstance(raw_scores, dict):
        return normalized

    for category, score in raw_scores.items():
        category_key = str(category).upper()
        if category_key in normalized and score is not None:
            with suppress(TypeError, ValueError):
                normalized[category_key] = float(score)
    return normalized


def _infer_category_from_clause(clause: Clause) -> str:
    """
    Infer category from clause data or metadata (Task 7.2).

    Categories:
    - BUDGET: Has budget/cost/amount/price fields
    - TIME: Has deadline/schedule/date/duration fields
    - LEGAL: Has contract/legal/warranty/notice fields
    - TECHNICAL: Has specification/BOM/material fields
    - QUALITY: Has inspection/standard/quality fields
    - SCOPE: Default for deliverables/scope fields
    """
    data = clause.data
    text_lower = clause.text.lower()

    # Check data fields first
    budget_keywords = {"budget", "cost", "amount", "price", "planned", "current", "total", "payment"}
    time_keywords = {"deadline", "schedule", "date", "duration", "milestone", "end_date", "start_date"}
    legal_keywords = {"contract", "legal", "warranty", "notice", "penalty", "insurance", "term"}
    technical_keywords = {"specification", "bom", "material", "lead_time", "spec", "standard"}
    quality_keywords = {"inspection", "quality", "standard", "testing", "review"}

    if any(key in data for key in budget_keywords):
        return "BUDGET"
    if any(key in data for key in time_keywords):
        return "TIME"
    if any(key in data for key in legal_keywords):
        return "LEGAL"
    if any(key in data for key in technical_keywords):
        return "TECHNICAL"
    if any(key in data for key in quality_keywords):
        return "QUALITY"

    # Fallback: check text content
    if any(keyword in text_lower for keyword in ["budget", "cost", "$", "usd"]):
        return "BUDGET"
    if any(keyword in text_lower for keyword in ["deadline", "schedule", "milestone", "date"]):
        return "TIME"
    if any(keyword in text_lower for keyword in ["contract", "legal", "warranty"]):
        return "LEGAL"
    if any(keyword in text_lower for keyword in ["specification", "material", "bom"]):
        return "TECHNICAL"
    if any(keyword in text_lower for keyword in ["quality", "inspection", "standard"]):
        return "QUALITY"

    # Default to SCOPE
    return "SCOPE"


def _convert_enriched_to_coherence_result(enriched: EnrichedCoherenceResult) -> CoherenceResult:
    """
    Convert EnrichedCoherenceResult to CoherenceResult for backward compatibility (Task 7.3).

    This preserves the existing API contract while using the new scoring engine.
    """
    return CoherenceResult(
        overall_score=enriched.overall_score,
        alerts=enriched.alerts,
        category_breakdown=enriched.category_breakdown,
        calculated_at=enriched.calculated_at,
        # S3: Health must disclose why a dimension remains unassessed even
        # through the default public endpoint (include_diagnostics=False).
        # Dropping these nullable canonical fields turned a legitimate NULL
        # score into an unexplained result with missingDimensions=[] in UI.
        score_reason=enriched.score_reason,
        score_missing_dimensions=enriched.score_missing_dimensions,
    )


_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "LEGAL":     ["penalty", "notice", "terminat", "warrant", "liabilit", "indemnif", "arbitrat", "dispute", "insurance"],
    "TIME":      ["completion", "milestone", "delay", "deadline", "schedule", "float", "duration", "commencement"],
    "BUDGET":    ["payment", "price", "invoice", "retention", "advance", "contract sum", "contract price", "lump sum"],
    "TECHNICAL": ["specification", "standard", "iso", "astm", "equipment", "bom", "engineering", "design"],
    "QUALITY":   ["inspection", "test", "commissioning", "defect", "quality", "acceptance"],
    "SCOPE":     ["deliverable", "scope of work", "scope of supply", "shall supply", "shall provide", "shall design"],
}

# Clauses per category on targeted pass; fallback fills remainder up to max_chunks.
_CLAUSES_PER_CATEGORY = 10


# Lane C / C3a: every clause-like source of /coherence/evaluate reads only the
# trusted-current revision of each document (one shared rule, fail closed).
_CURRENT_CLAUSE_JOIN = (
    f"CROSS JOIN LATERAL {current_revision_lateral('c.document_id', 'c.tenant_id')} AS cur"
)
# A contract that still awaits approval (a PROPOSED artifact pending) is not canonical input: its clauses
# feed neither the rules nor the completion-deadline comparison (#1133). Other document types keep the
# plain current-revision scope.
_CLAUSE_IN_CURRENT_SCOPE = (
    f"{clause_in_current_scope('c', 'cur')} AND {contract_input_in_current_scope('d', 'cur')}"
)
_CURRENT_DOCUMENT_JOIN = (
    f"CROSS JOIN LATERAL {current_revision_lateral('d.id', 'd.tenant_id')} AS cur"
)


def _build_clause(row: Sequence[object]) -> Clause | None:
    clause_id = str(row[0])
    text_value = str(row[1]) if row[1] else ""
    extracted = row[2] or {}
    doc_id = str(row[3])
    doc_type = str(row[4]) if row[4] else "unknown"
    if not text_value:
        return None
    extracted_dict = extracted if isinstance(extracted, dict) else {}
    affected_categories = extracted_dict.get("affected_categories")
    # A technical specification is a document family, not a seventh Coherence
    # dimension. Preserve its exact source family for evidence deep links while
    # routing its numbered requirements into the canonical TECHNICAL category.
    canonical_family_category = (
        "TECHNICAL" if doc_type in {"technical_spec", "specification"} else doc_type.upper()
    )
    if not isinstance(affected_categories, list) or not affected_categories:
        fallback_category = extracted_dict.get("category", canonical_family_category)
        category = str(fallback_category).upper()
        affected_categories = [
            "TECHNICAL" if category in {"TECHNICAL_SPEC", "SPECIFICATION"} else category
        ]
    clause_data = {
        "document_id": doc_id,
        "source": "persisted_clause",
        "source_document_type": doc_type,
        "category": affected_categories[0],
        "affected_categories": affected_categories,
        **extracted_dict,
    }
    if doc_type in {"technical_spec", "specification"}:
        # Metadata for N8 CategoryRouter is intentionally technical-only:
        # do NOT reclassify any contract, budget, or schedule in this S3 PR.
        clause_data["document_type"] = doc_type
    if (
        doc_type in {"technical_spec", "specification"}
        and isinstance(extracted_dict.get("technical_requirement"), dict)
    ):
        # An approved SOURCE allows citation but does not prove the building
        # meets that requirement. The deterministic extraction records only
        # unverified obligations, even when the source artifact is trusted.
        # The graph may show the exact evidence and findings, but TECHNICAL
        # must remain unassessed (NULL) until an independent compliance
        # assessment has its own authority. Never synthesize that authority
        # from the section text or the source's HITL approval.
        clause_data["category"] = "TECHNICAL"
        clause_data["affected_categories"] = ["TECHNICAL"]
        clause_data["assessment_unavailable"] = {
            "TECHNICAL": "TECHNICAL_SOURCE_ONLY_COMPLIANCE_UNVERIFIED"
        }
    return Clause(
        id=clause_id,
        text=text_value,
        data=clause_data,
    )


def _append_unique_clause(
    row: Sequence[object],
    clauses: list[Clause],
    seen_ids: set[str],
) -> bool:
    clause_id = str(row[0])
    if clause_id in seen_ids:
        return False
    clause = _build_clause(row)
    if not clause:
        return False
    clauses.append(clause)
    seen_ids.add(clause_id)
    return True


async def get_clauses_from_rag(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    max_chunks: int = 50,
) -> list[Clause]:
    """
    Resolve coherence clauses with this precedence:
    1. Persisted document clauses — category-targeted multi-query
    2. RAG chunks
    3. Parsed document text fallback

    Category-targeted strategy: run one keyword-filtered query per category
    (LEGAL, TIME, BUDGET, TECHNICAL, QUALITY, SCOPE), take up to
    _CLAUSES_PER_CATEGORY hits each, deduplicate, then fill remaining budget
    with a chronological fallback so boilerplate clauses are still present.
    """
    targeted_clauses = await _get_persisted_clause_candidates(
        db, project_id, tenant_id, max_chunks
    )
    targeted_clauses = await _with_budget_clause_candidates(
        targeted_clauses, db, project_id, tenant_id
    )
    targeted_clauses = await _with_schedule_clause_candidates(
        targeted_clauses, db, project_id, tenant_id, max_chunks=max_chunks
    )
    if targeted_clauses:
        return targeted_clauses

    rag_clauses = await _get_rag_chunk_clauses(db, project_id, tenant_id, max_chunks)
    if rag_clauses:
        return rag_clauses

    return await _get_parsed_text_fallback_clauses(db, project_id, tenant_id)


async def _with_budget_clause_candidates(
    clauses: list[Clause],
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
) -> list[Clause]:
    """Return persisted clauses plus synthetic budget clauses, without duplicate IDs."""
    combined = list(clauses)
    seen_ids = {clause.id for clause in clauses}
    for clause in await build_budget_clauses(db, project_id, tenant_id):
        if clause.id not in seen_ids:
            combined.append(clause)
            seen_ids.add(clause.id)
    return combined


async def _with_schedule_clause_candidates(
    clauses: list[Clause],
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    *,
    max_chunks: int,
) -> list[Clause]:
    """Return persisted clauses plus tenant-scoped synthetic schedule clauses."""
    combined = list(clauses)
    seen_ids = {clause.id for clause in clauses}
    for clause in await build_schedule_clauses(
        db,
        project_id,
        tenant_id,
        max_items=max_chunks,
    ):
        if clause.id not in seen_ids:
            combined.append(clause)
            seen_ids.add(clause.id)
    return combined


async def _get_persisted_clause_candidates(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    max_chunks: int,
) -> list[Clause]:
    """Load persisted document clauses using category-targeted queries."""
    seen_ids: set[str] = set()
    base_query = f"""
        SELECT c.id, c.full_text, c.extracted_entities, d.id, d.document_type::text
        FROM clauses c
        JOIN documents d ON c.document_id = d.id
        JOIN projects p ON d.project_id = p.id
        {_CURRENT_CLAUSE_JOIN}
        WHERE d.project_id = CAST(:project_id AS uuid)
          AND p.tenant_id = CAST(:tenant_id AS uuid)
          AND {_CLAUSE_IN_CURRENT_SCOPE}
          -- A lone PROPOSED technical revision can be 'resolved' but untrusted.
          AND (d.document_type::text NOT IN ('technical_spec', 'specification') OR cur.trusted)
          AND LOWER(c.full_text) LIKE ANY(CAST(:keyword_patterns AS text[]))
        ORDER BY c.created_at ASC
        LIMIT :limit
    """
    targeted_clauses = await _load_category_clause_candidates(
        db, base_query, project_id, tenant_id, seen_ids
    )

    remaining = max(0, max_chunks - len(targeted_clauses))
    if remaining > 0:
        targeted_clauses.extend(
            await _load_fallback_clause_candidates(
                db, project_id, tenant_id, remaining, seen_ids
            )
        )

    return targeted_clauses


async def _load_category_clause_candidates(
    db: AsyncSession,
    base_query: str,
    project_id: UUID,
    tenant_id: UUID,
    seen_ids: set[str],
) -> list[Clause]:
    clauses: list[Clause] = []
    for _category, keywords in _CATEGORY_KEYWORDS.items():
        result = await db.execute(
            text(base_query),
            {
                "project_id": str(project_id),
                "tenant_id": str(tenant_id),
                "limit": _CLAUSES_PER_CATEGORY,
                "keyword_patterns": [f"%{kw.lower()}%" for kw in keywords],
            },
        )
        for row in result.fetchall():
            _append_unique_clause(row, clauses, seen_ids)
    return clauses


async def _load_fallback_clause_candidates(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    remaining: int,
    seen_ids: set[str],
) -> list[Clause]:
    fallback_stmt = text(f"""
        SELECT c.id, c.full_text, c.extracted_entities, d.id, d.document_type::text
        FROM clauses c
        JOIN documents d ON c.document_id = d.id
        JOIN projects p ON d.project_id = p.id
        {_CURRENT_CLAUSE_JOIN}
        WHERE d.project_id = CAST(:project_id AS uuid)
          AND p.tenant_id = CAST(:tenant_id AS uuid)
          AND {_CLAUSE_IN_CURRENT_SCOPE}
          AND (d.document_type::text NOT IN ('technical_spec', 'specification') OR cur.trusted)
        ORDER BY c.created_at ASC
        LIMIT :limit
    """)
    fallback_result = await db.execute(
        fallback_stmt,
        {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "limit": remaining + len(seen_ids),
        },
    )
    clauses: list[Clause] = []
    for row in fallback_result.fetchall():
        if _append_unique_clause(row, clauses, seen_ids) and len(clauses) >= remaining:
            break
    return clauses


async def _get_rag_chunk_clauses(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    max_chunks: int,
) -> list[Clause]:
    """Load RAG chunk fallback clauses."""
    stmt = text(f"""
        SELECT dc.content, dc.metadata, dc.document_id
        FROM document_chunks dc
        JOIN projects p ON dc.project_id = p.id
        JOIN documents d ON d.id = dc.document_id AND d.tenant_id = dc.tenant_id
        {current_chunk_join("dc")}
        WHERE dc.project_id = CAST(:project_id AS uuid)
          AND p.tenant_id = CAST(:tenant_id AS uuid)
          AND {chunk_in_current_scope("dc", "cur")}
          AND (d.document_type::text NOT IN ('technical_spec', 'specification') OR cur.trusted)
          AND {contract_input_in_current_scope("d", "cur")}
        ORDER BY dc.created_at DESC
        LIMIT :limit
    """)
    result = await db.execute(
        stmt,
        {"project_id": str(project_id), "tenant_id": str(tenant_id), "limit": max_chunks}
    )
    rows = result.fetchall()

    clauses = []
    for i, row in enumerate(rows):
        metadata = row[1] or {}
        doc_id = str(row[2]) if row[2] else str(project_id)
        inferred_category = str(metadata.get("document_type", "unknown")).upper()
        clause = Clause(
            id=f"chunk_{i}_{doc_id[:8]}",
            text=row[0],
            data={
                "document_id": doc_id,
                "source": "rag_chunk",
                "source_document_type": metadata.get("document_type", "unknown"),
                "category": inferred_category,
                "affected_categories": [inferred_category],
            },
        )
        clauses.append(clause)

    return clauses


async def _get_parsed_text_fallback_clauses(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
) -> list[Clause]:
    """Load parsed document text fallback clauses."""
    fallback_stmt = text(f"""
        SELECT d.id, d.document_type::text, d.document_metadata
        FROM documents d
        JOIN projects p ON d.project_id = p.id
        {_CURRENT_DOCUMENT_JOIN}
        WHERE d.project_id = CAST(:project_id AS uuid)
          AND p.tenant_id = CAST(:tenant_id AS uuid)
          AND {parsed_text_in_current_scope("d", "cur")}
          AND (d.document_type::text NOT IN ('technical_spec', 'specification') OR cur.trusted)
          AND {contract_input_in_current_scope("d", "cur")}
          AND d.upload_status IN ('parsed', 'parsed_pending_analysis', 'analyzed')
        ORDER BY d.created_at DESC
    """)
    fallback_result = await db.execute(
        fallback_stmt,
        {"project_id": str(project_id), "tenant_id": str(tenant_id)},
    )
    documents = fallback_result.fetchall()

    fallback_clauses = []
    for row in documents:
        doc_id = str(row[0])
        doc_type = row[1] or "unknown"
        metadata = row[2] or {}
        parsed_text = metadata.get("parsed_text") if isinstance(metadata, dict) else None
        if not isinstance(parsed_text, str) or not parsed_text.strip():
            continue
        normalized_doc_type = str(doc_type).upper()
        fallback_clauses.append(
            Clause(
                id=f"parsed_{doc_id[:8]}",
                text=parsed_text.strip(),
                data={
                    "document_id": doc_id,
                    "source": "document_metadata.parsed_text",
                    "source_document_type": doc_type,
                    "category": normalized_doc_type,
                    "affected_categories": [normalized_doc_type],
                },
            )
        )
    return fallback_clauses


# Map coherence alert severity strings to the alerts-table severity enum.
_COHERENCE_ALERT_SEVERITY: dict[str, AlertSeverity] = {
    "critical": AlertSeverity.CRITICAL,
    "high": AlertSeverity.HIGH,
    "medium": AlertSeverity.MEDIUM,
    "low": AlertSeverity.LOW,
}


def _coherence_alert_category(value: object) -> str:
    key = str(getattr(value, "value", value) or "").strip().upper()
    return {
        "SCHEDULE": "TIME",
        "FINANCIAL": "BUDGET",
        "GENERAL": "SCOPE",
    }.get(key, key or "SCOPE")


def _uuid_or_none(value: object) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None

def _split_clause_locators(value: object) -> list[str]:
    """Split detector locators that encode multiple clause identities."""

    raw = str(value or "").strip()
    if not raw:
        return []
    return [part.strip() for part in raw.split("|") if part.strip()]


def _coherence_alert_to_create(
    *,
    project_id: UUID,
    alert: Any,
    clauses: Sequence[Clause],
    persisted_clause_documents: dict[UUID, UUID],
) -> AlertCreate:
    evidence = getattr(alert, "evidence", None)
    source_locator = (
        str(getattr(evidence, "source_clause_id", "") or "") if evidence else ""
    )
    # The caller's clause payload is diagnostic data, not provenance authority.
    # Preserve the call contract, but never infer document identity from its metadata.
    _ = clauses
    source_locators = _split_clause_locators(source_locator)
    candidate_clause_ids = [_uuid_or_none(locator) for locator in source_locators]
    # Composite documentary provenance is all-or-nothing. Promoting only the
    # current subset would lend partial authority to a finding that still
    # depends on stale/external evidence.
    all_locators_verified = bool(source_locators) and all(
        candidate is not None and candidate in persisted_clause_documents
        for candidate in candidate_clause_ids
    )
    verified_clause_ids = (
        [candidate for candidate in candidate_clause_ids if candidate is not None]
        if all_locators_verified
        else []
    )

    source_clause_id = verified_clause_ids[0] if verified_clause_ids else None
    related_clause_ids = verified_clause_ids[1:] or None
    verified_document_ids: list[str] = []
    for clause_id in verified_clause_ids:
        document_id = str(persisted_clause_documents[clause_id])
        if document_id not in verified_document_ids:
            verified_document_ids.append(document_id)

    # Only a DB-verified current clause in this tenant/project can authorize a
    # document association. A stale, external or synthetic locator must not
    # promote caller-supplied clause.data["document_id"] into alert provenance.
    source_document_id = verified_document_ids[0] if verified_document_ids else None
    detection_evidence: dict[str, Any] | None = None
    if evidence is not None:
        detection_evidence = {
            "source_clause_id": source_locator or None,
            "source_document_id": source_document_id,
            "claim": str(getattr(evidence, "claim", "") or ""),
            "quote": str(getattr(evidence, "quote", "") or ""),
        }
        # S4: pointers to the original Budget rows / Schedule activities the finding rests on; they come from the
        # parser's own observation, and every reader re-verifies them (tenant, bytes, authority) before showing a cell.
        pointers = [
            ref.model_dump(mode="json")
            for ref in structured_source_refs(
                [
                    s.model_dump(mode="json") if hasattr(s, "model_dump") else s
                    for s in (getattr(evidence, "structured_sources", None) or [])
                ]
            )
        ]
        if pointers:
            detection_evidence["structured_sources"] = pointers
        # The contract side is separately sourced. Original identity is
        # checked against canonical current clause+revision before COMMIT.
        contract_source = getattr(evidence, "contract_source", None)
        if isinstance(contract_source, dict):
            detection_evidence["contract_source"] = dict(contract_source)
    affected_entities: dict[str, Any] = {}
    if verified_document_ids:
        affected_entities["documents"] = verified_document_ids
    elif source_document_id:
        affected_entities["documents"] = [source_document_id]

    severity_key = str(getattr(alert.severity, "value", alert.severity)).lower()
    message = (getattr(alert, "message", None) or "Coherence issue detected.").strip()
    return AlertCreate(
        project_id=project_id,
        analysis_id=None,
        severity=_COHERENCE_ALERT_SEVERITY.get(
            severity_key, AlertSeverity.MEDIUM
        ),
        alert_type=AlertType.COHERENCE,
        rule_id=getattr(alert, "rule_id", None),
        category=_coherence_alert_category(getattr(alert, "category", None)),
        title=message[:255],
        description=message,
        source_clause_id=source_clause_id,
        related_clause_ids=related_clause_ids,
        affected_entities=affected_entities,
        recommendation=None,
        impact_level=None,
        alert_metadata={
            "source": "coherence_evaluate",
            "detection_evidence": detection_evidence,
            **({"coherence_facts": dict(evidence.facts)}
               if evidence is not None and isinstance(getattr(evidence, "facts", None), dict) else {}),
            **({"assessment_state": "PROVISIONAL", "scoring_eligible": False}
               if str(getattr(alert, "rule_id", "")).startswith("ADV-")
               and str(getattr(alert, "rule_id", "")).endswith("-PROVISIONAL") else {}),
            **({"economic_discrepancy_key": evidence.economic_discrepancy_key,
                "severity_qualification": "NUMERIC_MATERIALITY_NOT_VERIFIED_CONTRACTUAL_LOSS"}
               if evidence is not None and evidence.economic_discrepancy_key else {}),
        },
    )


async def _verified_persisted_clause_documents(
    *,
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    alerts: Sequence[Any],
) -> dict[UUID, UUID]:
    """Return only clause/document pairs inside C3a trusted-current truth.

    Clause UUID shape and project membership are insufficient once historical
    revisions remain queryable. Reuse C3a's canonical current-revision SQL
    predicate rather than re-deriving temporal authority in Line B.
    """
    candidate_set: set[UUID] = set()
    for alert in alerts:
        evidence = getattr(alert, "evidence", None)
        if evidence is None:
            continue
        for locator in _split_clause_locators(
            getattr(evidence, "source_clause_id", None)
        ):
            candidate = _uuid_or_none(locator)
            if candidate is not None:
                candidate_set.add(candidate)
    candidates = sorted(candidate_set, key=str)

    if not candidates:
        return {}

    candidate_params = {
        f"candidate_{index}": str(candidate)
        for index, candidate in enumerate(candidates)
    }
    candidate_sql = ", ".join(
        f"CAST(:candidate_{index} AS uuid)"
        for index in range(len(candidates))
    )
    statement = text(
        f"""
        SELECT c.id, c.document_id
        FROM clauses c
        JOIN documents d ON d.id = c.document_id
        CROSS JOIN LATERAL
            {current_revision_lateral("c.document_id", "c.tenant_id")} AS cur
        WHERE c.id IN ({candidate_sql})
          AND c.tenant_id = CAST(:tenant_id AS uuid)
          AND d.tenant_id = CAST(:tenant_id AS uuid)
          AND d.project_id = CAST(:project_id AS uuid)
          -- A uniquely resolvable single PROPOSED revision is NOT approved
          -- provenance. Only a trusted-current artifact may authorize an
          -- Alerts foreign-key/document deep link (ACC-01 S4).
          AND cur.trusted
          AND {clause_in_current_scope("c", "cur")}
        """
    )
    rows = (
        await db.execute(
            statement,
            {
                **candidate_params,
                "tenant_id": str(tenant_id),
                "project_id": str(project_id),
            },
        )
    ).all()
    return {row.id: row.document_id for row in rows}


# A document the evaluation does not read -- it has no usable current revision (unresolved: several revisions
# and none approved, with or without a pending proposal), or it is a contract/budget that is not canonical
# input -- is NOT evaluated. "Not evaluated" is never "resolved": while one exists the evaluation is
# incomplete and must not auto-resolve alerts (B1 spec 7.4, #1133). A WBS source is never analysed, so a second
# revision of it can never be approved and is not counted. Coarse on purpose: it blocks resolving
# for the whole project, which fails closed (an alert stays open until the revision question is settled).
_DOCUMENTS_EXCLUDED_FROM_EVALUATION_SQL = text(f"""
    SELECT count(*)
    FROM documents d
    CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
    WHERE d.project_id = CAST(:project_id AS uuid)
      AND d.tenant_id = CAST(:tenant_id AS uuid)
      AND ((NOT cur.resolved AND d.document_type::text <> 'wbs')
           OR (d.document_type::text IN ('contract', 'budget') AND NOT cur.canonical))
""")


async def _documents_excluded_from_evaluation(db: AsyncSession, project_id: UUID, tenant_id: UUID) -> bool:
    count = await db.scalar(
        _DOCUMENTS_EXCLUDED_FROM_EVALUATION_SQL, {"project_id": str(project_id), "tenant_id": str(tenant_id)}
    )
    return bool(count)



# Contract documents that are not canonical input: awaiting a human decision (or without a usable
# current revision). Only the contract is asked for; other types keep their own rules.
_CONTRACTS_AWAITING_APPROVAL_SQL = text(f"""
    SELECT count(*)
    FROM documents d
    CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
    WHERE d.project_id = CAST(:project_id AS uuid)
      AND d.tenant_id = CAST(:tenant_id AS uuid)
      AND d.document_type::text = 'contract'
      AND NOT (CASE WHEN :selective THEN cur.trusted ELSE cur.canonical END)
""")


async def _contracts_awaiting_approval(db: AsyncSession, project_id: UUID, tenant_id: UUID) -> bool:
    from src.analysis.domain.selective_review import enabled

    # No legacy single-revision fallback before a B1 candidate exists.
    count = await db.scalar(
        _CONTRACTS_AWAITING_APPROVAL_SQL,
        {"project_id": str(project_id), "tenant_id": str(tenant_id), "selective": enabled()},
    )
    return bool(count)


# Every contract that is not canonical input was REJECTED by a human (it has a rejected candidate and no proposed or
# trusted one): that is a different state from "awaiting a decision" and is reported as such.
_CONTRACTS_ALL_REJECTED_SQL = text(f"""
    SELECT coalesce(bool_and(
        EXISTS (SELECT 1 FROM document_artifacts a
                WHERE a.document_id = d.id AND a.tenant_id = d.tenant_id AND a.trust_state = 'rejected')
        AND NOT EXISTS (SELECT 1 FROM document_artifacts a
                WHERE a.document_id = d.id AND a.tenant_id = d.tenant_id
                  AND a.trust_state IN ('proposed', 'trusted'))
    ), false)
    FROM documents d
    CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
    WHERE d.project_id = CAST(:project_id AS uuid)
      AND d.tenant_id = CAST(:tenant_id AS uuid)
      AND d.document_type::text = 'contract'
      AND NOT cur.canonical
""")


async def _contract_withheld_reason(db: AsyncSession | None, project_id: UUID, tenant_id: UUID) -> str:
    """Given that the contract blocks a Score: REJECTED by a human, or still awaiting a decision.

    Called only after ``_contracts_awaiting_approval`` answered True. Without a session the state cannot be
    refined and stays "awaiting a decision" (the conservative reading).
    """
    if db is None:
        return CONTRACT_PENDING_APPROVAL
    rejected = await db.scalar(
        _CONTRACTS_ALL_REJECTED_SQL, {"project_id": str(project_id), "tenant_id": str(tenant_id)}
    )
    return CONTRACT_REJECTED if rejected is True else CONTRACT_PENDING_APPROVAL


def _contract_pending_approval_result(
    include_diagnostics: bool,
    reason: str = CONTRACT_PENDING_APPROVAL,
) -> CoherenceResult | EnrichedCoherenceResult:
    """Explicit state for a project whose contract is awaiting a decision (or was rejected): nothing is evaluated."""
    missing = sorted(_CATEGORY_KEYWORDS)
    limitation = {
        "CONTRACT": "The contract source was rejected; nothing was evaluated."
        if reason == CONTRACT_REJECTED
        else "The contract is awaiting approval; nothing was evaluated."
    }
    if include_diagnostics:
        return EnrichedCoherenceResult(
            overall_score=None,
            score_reason=reason,
            score_missing_dimensions=missing,
            evidence_limitations=limitation,
        )
    return CoherenceResult(
        overall_score=None,
        alerts=[],
        score_reason=reason,
        score_missing_dimensions=missing,
    )


# An absent advisory is not proof of correction: contract selection is bounded.
# A specific old deadline advisory can be resolved on positive evidence from a
# different, trusted revision of the same contract and a sourced schedule finish.
# Read all persisted completion-date declarations of that revision, not the
# bounded clause selection. Never infer authority from a detector's message.
_APPROVED_DEADLINE_CORRECTION_SQL = text(f"""
    SELECT a.id AS alert_id, c.extracted_entities->'completion_deadline' AS deadline
    FROM alerts a
    JOIN clauses prior ON prior.tenant_id = a.tenant_id
      AND prior.id::text = coalesce(
          a.source_clause_id::text,
          split_part(a.alert_metadata->'detection_evidence'->>'source_clause_id', '|', 1)
      )
    JOIN documents d ON d.id = prior.document_id AND d.tenant_id = a.tenant_id
    CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
    JOIN clauses c ON c.document_id = d.id AND c.tenant_id = d.tenant_id
      AND c.revision_id = cur.revision_id
    WHERE a.project_id = CAST(:project_id AS uuid)
      AND a.tenant_id = CAST(:tenant_id AS uuid)
      AND d.project_id = a.project_id
      AND d.document_type::text = 'contract'
      AND a.alert_type::text = 'coherence'
      AND a.rule_id = 'ADV-SCHDEAD-PROVISIONAL'
      AND a.status::text = 'open'
      AND a.alert_metadata->>'source' = 'coherence_evaluate'
      AND cur.trusted AND prior.revision_id <> cur.revision_id
      AND c.extracted_entities->'completion_deadline' IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM documents other
          WHERE other.project_id = d.project_id AND other.tenant_id = d.tenant_id
            AND other.document_type::text = 'contract' AND other.id <> d.id
      )
""")


def _exact_calendar_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


async def _approved_deadline_corrections(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    schedule: dict[str, Any] | None,
) -> frozenset[UUID]:
    if not isinstance(schedule, dict) or schedule.get("reason") or schedule.get("unassessed_rows", 0):
        return frozenset()
    if not all(schedule.get(key) for key in ("document_id", "revision_id", "source_locator")):
        return frozenset()
    finish = _exact_calendar_date(schedule.get("date"))
    if finish is None:
        return frozenset()
    rows = (await db.execute(
        _APPROVED_DEADLINE_CORRECTION_SQL,
        {"project_id": str(project_id), "tenant_id": str(tenant_id)},
    )).all()
    deadlines: dict[UUID, set[date | None]] = {}
    for alert_id, declaration in rows:
        deadline = None
        if (
            isinstance(declaration, dict)
            and declaration.get("kind") == "CONTRACT_COMPLETION_DEADLINE"
            and declaration.get("basis") == "stated_in_clause_text"
            and not declaration.get("ambiguous")
        ):
            deadline = _exact_calendar_date(declaration.get("date"))
        deadlines.setdefault(alert_id, set()).add(deadline)
    resolved: set[UUID] = set()
    for alert_id, dates in deadlines.items():
        if len(dates) == 1:
            deadline = next(iter(dates))
            if deadline is not None and finish <= deadline:
                resolved.add(alert_id)
    return frozenset(resolved)


async def _mirror_coherence_alerts_to_alerts_table(
    *,
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
    alerts: Sequence[Any],
    clauses: Sequence[Clause] = (),
    auto_resolve: bool = True,
    evaluation_complete: bool = True,
    schedule_planned_finish: dict[str, Any] | None = None,
) -> _CoherenceAlertReconciliation:
    """Reconcile findings and return the durable disposition truth for this transaction.

    The project-scoped advisory lock serializes concurrent evaluations. The service
    deliberately does not commit: the caller owns the transaction so Alert lifecycle
    and the resulting Coherence score become durable together.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:mirror_key))"),
        {"mirror_key": f"coherence-alerts:{tenant_id}:{project_id}"},
    )
    persisted_clause_documents = await _verified_persisted_clause_documents(
        db=db,
        project_id=project_id,
        tenant_id=tenant_id,
        alerts=alerts,
    )
    payloads = [
        _coherence_alert_to_create(
            project_id=project_id,
            alert=alert,
            clauses=clauses,
            persisted_clause_documents=persisted_clause_documents,
        )
        for alert in alerts
    ]
    # Resolve original XLSX rows against CURRENT tenant-scoped revisions.
    # This is source navigation only: never grants clause/HITL approval.
    await resolve_alert_original_rows(
        db, tenant_id=tenant_id, project_id=project_id, payloads=payloads,
    )
    annotate_related_economic_alerts(payloads)
    service = AlertGeneratorService(SqlAlchemyAlertRepository(db))
    may_resolve = (
        auto_resolve and evaluation_complete
        and not await _documents_excluded_from_evaluation(db, project_id, tenant_id)
    )
    resolved_deadline_alert_ids: frozenset[UUID] = frozenset()
    if may_resolve and not any(
        item.rule_id in {"ADV-SCHDEAD-PROVISIONAL", "DET-CRS-SCHDEAD"} for item in payloads
    ):
        resolved_deadline_alert_ids = await _approved_deadline_corrections(
            db, project_id, tenant_id, schedule_planned_finish
        )
    records = await service.process_violations(
        project_id=project_id,
        tenant_id=tenant_id,
        violations=payloads,
        auto_resolve=may_resolve,
        commit=False,
        resolved_deadline_alert_ids=resolved_deadline_alert_ids,
    )
    finding_keys = tuple(service.finding_key(payload) for payload in payloads)
    records_by_finding_key: dict[str, Any] = {}
    for record in records:
        metadata = dict(getattr(record, "alert_metadata", None) or {})
        key = metadata.get("finding_key") or metadata.get("fingerprint")
        if isinstance(key, str) and key:
            records_by_finding_key[key] = record
    return _CoherenceAlertReconciliation(
        finding_keys_by_alert_index=finding_keys,
        records_by_finding_key=records_by_finding_key,
    )


def _is_validated_false_positive(record: Any | None) -> bool:
    if record is None:
        return False
    status_value = str(getattr(getattr(record, "status", None), "value", getattr(record, "status", "")))
    if status_value != AlertStatus.DISMISSED.value:
        return False
    metadata = dict(getattr(record, "alert_metadata", None) or {})
    current_basis = metadata.get("current_observation_key")
    reviewed_basis = metadata.get("disposition_basis_key")
    return bool(
        metadata.get("disposition") == "false_positive"
        and isinstance(current_basis, str)
        and current_basis
        and reviewed_basis == current_basis
    )


def _coverage_from_breakdown(result: EnrichedCoherenceResult) -> tuple[dict[str, bool], set[str]]:
    coverage = dict.fromkeys(COHERENCE_CATEGORIES, False)
    budget_throttled: set[str] = set()
    for item in result.category_breakdown:
        category = canonical_category_name(str(item.category))
        if category not in coverage:
            continue
        if item.state in {"assessed_clean", "assessed_findings"}:
            coverage[category] = True
        elif item.state == "budget_throttled":
            budget_throttled.add(category)
    return coverage, budget_throttled


def _apply_disposition_aware_rescore(
    result: EnrichedCoherenceResult,
    reconciliation: _CoherenceAlertReconciliation,
    *,
    clauses: Sequence[Clause],
    config: EvaluationConfig,
) -> EnrichedCoherenceResult:
    """Filter durable false positives before rerunning the same v1 ScoringService.

    Alerts provide disposition authority only. Scoring continues to use the complete
    FindingSignal objects (impact/confidence/materiality inputs), never a lossy Alert row.
    """
    signal_count = len(result.finding_signals)
    if len(reconciliation.finding_keys_by_alert_index) < signal_count:
        raise RuntimeError("COHERENCE_ALERT_SIGNAL_IDENTITY_MISMATCH")

    eligible_signals = []
    eligible_alert_indexes: list[int] = []
    seen_families: set[str] = set()
    excluded_false_positive_keys: set[str] = set()

    for index, signal in enumerate(result.finding_signals):
        finding_key = reconciliation.finding_keys_by_alert_index[index]
        if finding_key in seen_families:
            continue
        seen_families.add(finding_key)
        record = reconciliation.records_by_finding_key.get(finding_key)
        if _is_validated_false_positive(record):
            excluded_false_positive_keys.add(finding_key)
            continue
        eligible_signals.append(signal)
        eligible_alert_indexes.append(index)

    changed = (
        len(eligible_signals) != len(result.finding_signals)
        or len(seen_families) != len(result.finding_signals)
    )
    if not changed:
        return result

    coverage_map, budget_throttled = _coverage_from_breakdown(result)
    diagnostics = ScoringService().calculate_detailed(
        signals=eligible_signals,
        num_clauses=len(clauses),
        num_rules=12,
        poor_extraction_quality=config.poor_extraction_quality,
        coverage_map=coverage_map,
    )
    category_scores = diagnostics.category_scores or {}
    category_breakdown = _build_category_breakdown(
        eligible_signals,
        coverage_map,
        category_scores,
        budget_throttled_categories=budget_throttled,
    )

    # format_output guarantees the first N alerts correspond 1:1 with all_signals;
    # any trailing alert is a non-scoring meta alert and remains visible.
    active_alerts = [result.alerts[index] for index in eligible_alert_indexes]
    active_alerts.extend(result.alerts[signal_count:])

    logger.info(
        "coherence_disposition_rescore",
        excluded_false_positives=len(excluded_false_positive_keys),
        deduplicated_findings=len(result.finding_signals) - len(seen_families),
        score_before=result.overall_score,
        score_after=diagnostics.score,
    )
    return result.model_copy(
        update={
            "overall_score": diagnostics.score,
            "alerts": active_alerts,
            "category_breakdown": category_breakdown,
            "score_reason": diagnostics.reason,
            "score_missing_dimensions": diagnostics.missing_dimensions,
            "finding_signals": eligible_signals,
            "deterministic_findings_count": diagnostics.deterministic_findings,
            "llm_findings_count": diagnostics.llm_findings,
            "scope_factor": diagnostics.scope_factor,
            "penalty_density": diagnostics.penalty_density,
            "avg_impact": diagnostics.avg_impact,
            "avg_confidence": diagnostics.avg_confidence,
            "category_scores": diagnostics.category_scores,
            "audit_coverage": diagnostics.audit_coverage,
        }
    )


_TECHNICAL_PLIEGO_MARKERS: tuple[str, ...] = (
    "prescripciones técnicas",
    "prescripciones tecnicas",
    "especificaciones técnicas",
    "especificaciones tecnicas",
    "pliego técnico",
    "pliego tecnico",
)


def _technical_specs_referenced(clauses: Sequence[Clause]) -> bool:
    """True if any clause references a separate technical specifications document."""
    return any(
        marker in (clause.text or "").lower()
        for clause in clauses
        for marker in _TECHNICAL_PLIEGO_MARKERS
    )


def _annotate_missing_technical_hint(
    result: EnrichedCoherenceResult, clauses: Sequence[Clause]
) -> None:
    """Append an actionable hint to ``score_reason`` when TECHNICAL is withheld for
    lack of evidence but the documents reference an (unprovided) technical pliego.

    Honest by design: it never invents a technical score — it explains the
    withholding and tells the user which document to upload.
    """
    if "TECHNICAL" not in (result.score_missing_dimensions or []):
        return
    if not _technical_specs_referenced(clauses):
        return
    hint = (
        "Technical dimension withheld: the documents reference a technical "
        "specifications pliego (prescripciones técnicas) that was not provided. "
        "Upload the Pliego de prescripciones técnicas for a technical coherence score."
    )
    result.score_reason = (
        f"{result.score_reason} {hint}".strip() if result.score_reason else hint
    )


# ---- API Endpoint ----
@router.post(
    "/evaluate",
    response_model=CoherenceResult,
    summary="Evaluate Project Coherence",
    description="""
    Accepts a project's context and evaluates it against a predefined set of coherence rules.
    Returns a list of alerts and a calculated coherence score.

    Can work in two modes:
    1. With project_id: Fetches document clauses from RAG automatically
    2. With explicit clauses: Uses the provided clauses directly

    **v0.3 Features:**
    - Granular scoring (5-97 range) instead of binary 0/100
    - 27 deterministic evaluators across 6 categories + CROSS
    - Optional LLM semantic evaluation (disabled in low_budget_mode)
    - Optional RAG similarity detection for cross-document analysis
    - Add ?include_diagnostics=true to get detailed diagnostic information
    """,
)
async def evaluate_project_coherence(
    payload: CoherenceEvaluateRequest,
    include_diagnostics: bool = Query(
        default=False,
        description="Include detailed diagnostics in response",
    ),
    db: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
    flags_service: TenantFlagsService = Depends(get_flags_service),
) -> CoherenceResult | EnrichedCoherenceResult:
    """
    Evaluates the coherence of a project based on its context using v0.3 scoring engine.

    TASK-REV-004: Added current_user for tenant isolation.

    - **payload**: Contains project_id (to fetch from RAG) OR explicit clauses
    - **include_diagnostics**: If True, returns EnrichedCoherenceResult with diagnostics

    Returns the evaluation result, including alerts and a granular score (5-97 range).
    """
    return await _evaluate_project_coherence(
        payload, include_diagnostics=include_diagnostics, db=db,
        current_user=current_user, flags_service=flags_service,
    )


async def _evaluate_project_coherence(
    payload: CoherenceEvaluateRequest, *, include_diagnostics: bool,
    db: AsyncSession, current_user: Any, flags_service: TenantFlagsService | None,
    approval_metadata: dict[str, Any] | None = None,
) -> CoherenceResult | EnrichedCoherenceResult:
    """Same evaluator; the A17 worker owns the transaction and disables shadow/LLM."""
    from src.analysis.domain.selective_review import enabled as selective_enabled

    # A caller-supplied clause list must never bypass B1 source authority in a project.
    if selective_enabled() and payload.project_id and payload.clauses:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Project coherence requires canonical project sources in selective review mode.",
        )
    # Determine clauses source
    if payload.clauses:
        clauses = payload.clauses
    elif payload.project_id:
        # S3: a contract that has no canonical/approved current input blocks any
        # relational Coherence Score, even if Budget/Schedule clauses are already
        # searchable. The old check only ran when *no* RAG clauses existed, so it
        # could score unrelated documents before a human approved the contract.
        # A trusted revision A with proposed revision B remains canonical via
        # current_revision_lateral, so normal S6 revision continuity is preserved.
        if await _contracts_awaiting_approval(
            db, payload.project_id, current_user.tenant_id
        ):
            # Pending (or rejected) is not an evaluation result: do not persist a Score or
            # change the alert register before this human authority decision.
            return _contract_pending_approval_result(
                include_diagnostics,
                await _contract_withheld_reason(db, payload.project_id, current_user.tenant_id),
            )
        clauses = await get_clauses_from_rag(
            db, payload.project_id, current_user.tenant_id, payload.max_chunks
        )
        if not clauses:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No document clauses found. Please upload and parse documents first.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either project_id or clauses must be provided.",
        )

    logger.info(
        "coherence_evaluate_start",
        clauses_count=len(clauses),
        low_budget_mode=payload.low_budget_mode,
        include_rag_similarity=payload.include_rag_similarity,
        include_diagnostics=include_diagnostics,
    )

    # Resolve the LLM cross-clause depth flag per tenant (default off). Adds a bounded LLM
    # call to detect semantic contradictions between clause pairs; the deterministic floor
    # is always on regardless. Resolved here so the graph node stays free of the flags service.
    llm_crosscheck_enabled = False
    if flags_service is not None:
        try:
            llm_crosscheck_enabled = await coherence_llm_crosscheck_enabled_for_tenant(
                current_user.tenant_id, flags_service=flags_service
            )
        except Exception:
            logger.warning("coherence_llm_crosscheck_flag_resolution_failed", exc_info=True)

    # Load the project name for the project-identity (LOC-MISMATCH) comparator. Best-effort +
    # RLS-scoped (the session carries the tenant), so it only resolves the caller's own project.
    project_name: str | None = None
    if payload.project_id:
        with suppress(Exception):
            project_name = await db.scalar(
                select(ProjectORM.name).where(ProjectORM.id == payload.project_id)
            )

    # The schedule's observed planned finish (with its document/revision/row identity) for the
    # contract-completion comparator. Best-effort: a failure leaves the comparison absent.
    schedule_planned_finish: dict[str, Any] | None = None
    schedule_assessable = True
    if payload.project_id:
        try:
            schedule_planned_finish = await load_schedule_planned_finish(
                db, payload.project_id, current_user.tenant_id
            )
        except Exception:
            logger.warning("coherence_schedule_planned_finish_load_failed", exc_info=True)
            schedule_assessable = False
        # A schedule the comparison could not read (stale revision stamp, several schedules, malformed
        # observation) was not evaluated: that is not "fixed", so nothing may be auto-resolved.
        if isinstance(schedule_planned_finish, dict) and "reason" in schedule_planned_finish:
            schedule_assessable = False

    triad_source_rows: dict[str, list[dict[str, Any]]] = {}
    triad_assessable = True
    if selective_enabled() and payload.project_id and not payload.clauses:
        from src.coherence.cross_document.triad import load_triad_sources, triad_sources_complete

        triad_source_rows = await load_triad_sources(db, payload.project_id, current_user.tenant_id)
        triad_assessable = triad_sources_complete(clauses, triad_source_rows)
    # Create evaluation config
    config = EvaluationConfig(
        low_budget_mode=payload.low_budget_mode,
        include_rag_similarity=payload.include_rag_similarity,
        llm_crosscheck_enabled=llm_crosscheck_enabled,
        tenant_id=str(current_user.tenant_id),
        project_id=str(payload.project_id) if payload.project_id else None,
        project_name=project_name,
        schedule_planned_finish=schedule_planned_finish,
        triad_source_rows=triad_source_rows,
    )

    # Evaluate using LangGraph subgraph
    enriched_result = await evaluate_coherence_async(
        clauses=clauses,
        project_id=str(payload.project_id) if payload.project_id else "manual",
        config=config,
    )

    logger.info(
        "coherence_detection_complete",
        alerts_count=len(enriched_result.alerts),
        overall_score=enriched_result.overall_score,
    )
    detected_result = enriched_result
    reconciliation: _CoherenceAlertReconciliation | None = None

    # B1-09: durable human disposition is part of the scoring input authority.
    # Reconcile first (same transaction), then re-score the complete FindingSignals.
    # A validated false positive is excluded; ACKNOWLEDGED/accepted variance remains.
    # An incomplete audit may still surface evidence-backed findings. Preserve those
    # in the Alert ledger without inventing a score or auto-resolving older findings
    # that cannot be reassessed from the incomplete evidence.
    if payload.project_id and (
        enriched_result.overall_score is not None or enriched_result.alerts
    ):
        reconciliation = await _mirror_coherence_alerts_to_alerts_table(
            db=db,
            project_id=payload.project_id,
            tenant_id=current_user.tenant_id,
            alerts=enriched_result.alerts,
            clauses=clauses,
            auto_resolve=enriched_result.overall_score is not None,
            evaluation_complete=schedule_assessable and triad_assessable,
            schedule_planned_finish=schedule_planned_finish if not payload.clauses else None,
        )
        if enriched_result.overall_score is not None and isinstance(
            reconciliation, _CoherenceAlertReconciliation
        ):
            enriched_result = _apply_disposition_aware_rescore(
                enriched_result,
                reconciliation,
                clauses=clauses,
                config=config,
            )

    # Referenced-but-missing hint: if the technical dimension was withheld for lack
    # of evidence but the documents reference a technical specifications pliego, tell
    # the user what to upload — honest and actionable, never a fabricated score.
    _annotate_missing_technical_hint(enriched_result, clauses)

    # ADR-017 canary runs only after B1 disposition filtering so both scorers see
    # the same eligible finding set.
    enriched_result = await _maybe_apply_canonical_canary(
        enriched_result, tenant_id=current_user.tenant_id, flags_service=flags_service
    )

    logger.info(
        "coherence_evaluate_complete",
        alerts_count=len(enriched_result.alerts),
        findings_count=len(enriched_result.finding_signals),
        overall_score=enriched_result.overall_score,
        score_version=enriched_result.score_version,
    )

    # Persist result so the dashboard always reflects the latest evaluation.
    # Keep the exact detected FindingSignals and their identity basis so a later
    # validated false-positive review can replay the same scorer/version.
    if payload.project_id and enriched_result.overall_score is not None:
        scoring_snapshot = None
        if isinstance(reconciliation, _CoherenceAlertReconciliation):
            scoring_snapshot = build_scoring_snapshot(
                detected_result=detected_result,
                finding_keys_by_alert_index=reconciliation.finding_keys_by_alert_index,
                records_by_finding_key=reconciliation.records_by_finding_key,
                clauses=list(clauses),
                config=config,
                score_version=enriched_result.score_version or SCORE_VERSION_V1,
            )
        if approval_metadata is not None:
            scoring_snapshot = {**(scoring_snapshot or {}), **approval_metadata}
        # Normalize legacy "SCHEDULE"→"TIME" so dashboard sub_scores keys match COHERENCE_CATEGORIES
        _CAT_ALIAS = {"SCHEDULE": "TIME", "FINANCIAL": "BUDGET", "GENERAL": "SCOPE"}

        def _norm_cat(cat: str) -> str:
            key = cat.upper()
            return _CAT_ALIAS.get(key, key)

        category_scores = {
            _norm_cat(item.category): item.score
            for item in enriched_result.category_breakdown
        }
        category_details = [
            {
                "category": _norm_cat(item.category),
                "score": item.score,
                "alert_count": item.alert_count,
                "severity_breakdown": dict(item.severity_breakdown) if item.severity_breakdown else {},
                "impact_percentage": item.impact_percentage,
            }
            for item in enriched_result.category_breakdown
        ]
        alerts_data = [
            {
                "rule_id": a.rule_id,
                "severity": a.severity,
                "category": a.category,
                "message": a.message,
                "evidence": (
                    {
                        "source_clause_id": a.evidence.source_clause_id,
                        "claim": a.evidence.claim,
                        "quote": a.evidence.quote,
                    }
                    if a.evidence
                    else None
                ),
            }
            for a in enriched_result.alerts
        ]
        db.add(
            CoherenceResultORM(
                project_id=payload.project_id,
                tenant_id=current_user.tenant_id,
                global_score=round(enriched_result.overall_score),
                category_scores=category_scores,
                category_details=category_details,
                alerts=alerts_data,
                score_version=enriched_result.score_version or SCORE_VERSION_V1,
                score_reason=enriched_result.score_reason,
                score_missing_dimensions=enriched_result.score_missing_dimensions,
                scoring_snapshot=scoring_snapshot,
            )
        )
        # Alert lifecycle was reconciled before scoring with commit=False.
        # This one commit makes the disposition-aware score and Alert state durable together.
        if approval_metadata is None:
            await db.commit()
    elif approval_metadata is None and payload.project_id and (reconciliation is not None or enriched_result.score_reason):
        # A scoreless evaluation can still contain actionable findings. Persist the
        # alert ledger without creating a fake CoherenceResult or changing trusted
        # score authority. auto_resolve=False preserves older human dispositions.
        # S3: its REASON is kept as an append-only withheld-evaluation event so the persisted
        # dashboard can repeat it after a reload or a new login (never a number in its place).
        await record_withheld_evaluation(
            db,
            project_id=payload.project_id,
            tenant_id=current_user.tenant_id,
            actor_user_id=getattr(current_user, "id", None),
            reason=enriched_result.score_reason,
            missing_dimensions=list(enriched_result.score_missing_dimensions or []),
            score_version=enriched_result.score_version,
            alert_count=len(enriched_result.alerts),
        )
        await db.commit()

    # V2 shadow: run real CoherenceV2Orchestrator and emit delta event.
    # Guard mirrors _maybe_add_v2_dashboard: only fires when both flags are True.
    # Never raises — failures are caught so the V1 response is unaffected.
    # TASK-COH-V2-WIRE-ORCHESTRATOR
    if payload.project_id and approval_metadata is None:
        from src.config import get_settings  # local import — avoids circular dep
        _settings = get_settings()
        if (
            await _v2_enabled_for(current_user.tenant_id, flags_service)
            and getattr(_settings, "coherence_v2_shadow_mode", True)
        ):
            await _run_v2_shadow_on_evaluate(
                v1_result=enriched_result,
                project_id=payload.project_id,
                tenant_id=current_user.tenant_id,
                db=db,
                withheld_categories=v1_unassessed_reasons(clauses, enriched_result),
            )

    # Return diagnostics if requested (Task 7.4)
    if include_diagnostics:
        return enriched_result

    # Otherwise return backward-compatible response (Task 7.3)
    return _convert_enriched_to_coherence_result(enriched_result)


async def _maybe_apply_canonical_canary(
    result: EnrichedCoherenceResult,
    *,
    tenant_id: UUID,
    flags_service: TenantFlagsService | None,
) -> EnrichedCoherenceResult:
    """ADR-017 canary: re-score findings via the canonical scorer for enrolled tenants.

    Always emits the v1↔canonical delta (shadow signal). Substitutes the headline only when
    the tenant is enrolled AND the canonical scorer yields a score. Never raises — any
    failure falls back to the untouched v1 result so the canary can't break ``/evaluate``.
    """
    if result.overall_score is None or flags_service is None:
        return result
    try:
        enrolled = await coherence_canonical_canary_enabled_for_tenant(
            tenant_id, flags_service=flags_service
        )
        rescore = canonical_rescore(result.category_breakdown)
    except Exception:
        logger.warning("coherence_canary_rescore_failed", exc_info=True)
        return result

    delta = rescore.score - result.overall_score if rescore.score is not None else None
    logger.info(
        "coherence_canary_rescore",
        tenant_id=str(tenant_id),
        enrolled=enrolled,
        v1_score=result.overall_score,
        canonical_score=rescore.score,
        delta=delta,
    )
    if not enrolled or rescore.score is None:
        return result
    return _apply_canonical_rescore(result, rescore)


def _apply_canonical_rescore(
    result: EnrichedCoherenceResult, rescore: CanonicalRescore
) -> EnrichedCoherenceResult:
    """Return a copy carrying the canonical headline + per-category scores + v2 stamp."""
    updated_breakdown = [
        breakdown.model_copy(
            update={
                "score": rescore.category_scores.get(
                    canonical_category_name(str(breakdown.category)), breakdown.score
                )
            }
        )
        for breakdown in result.category_breakdown
    ]
    return result.model_copy(
        update={
            "overall_score": rescore.score,
            "category_breakdown": updated_breakdown,
            "score_version": SCORE_VERSION_V2,
            "score_reason": rescore.reason or "canonical_canary",
        }
    )


async def _run_v2_shadow_on_evaluate(
    v1_result: EnrichedCoherenceResult,
    project_id: UUID,
    tenant_id: UUID,
    db: AsyncSession,
    withheld_categories: dict[str, str] | None = None,
) -> None:
    """Run the real CoherenceV2Orchestrator in shadow mode (TASK-COH-V2-WIRE-ORCHESTRATOR).

    Fetches project document metadata (tenant-safe, no text/PII), runs the v2
    orchestrator, and emits a coherence.v1_v2_score_delta structlog event so the
    shadow path carries real bottom-up v2 scores instead of the v1-translation
    from adapt_v1_dashboard.

    Deterministic ConflictService candidates are already carried through the
    v2 orchestrator; this path does not use LLM inference.
    """
    try:
        # ``SET LOCAL`` from the primary v1 request is cleared by its explicit
        # commit above. Re-establish it for the shadow transaction before any
        # tenant-scoped read or forced-RLS v2 insert. Parameter binding keeps
        # the UUID out of SQL construction.
        await db.execute(
            text("SELECT set_config('app.current_tenant', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )
        from src.coherence.domain.budget_line_availability import (
            structured_budget_assessment,
        )
        from src.coherence.services.v2.aggregator_v2 import GlobalAggregatorV2
        from src.coherence.services.v2.category_aggregator import CategoryAggregator
        from src.coherence.services.v2.conflict_service import (
            ConflictCandidate,
            ConflictService,
            build_conflict_candidates,
        )
        from src.coherence.services.v2.evidence_service import EvidenceService
        from src.coherence.services.v2.orchestrator import (
            CoherenceV2Orchestrator,
            ProjectEvidenceInputs,
        )
        from src.coherence.services.v2.shadow_runner import ShadowRunner
        from src.documents.adapters.persistence.sqlalchemy_document_repository import (
            SqlAlchemyDocumentRepository,
        )

        # Fetch domain Document objects via the RLS-safe repository (double-filters
        # on project_id + tenant_id). limit=200 is a practical ceiling; truncation
        # risk is low for typical projects but noted here as a known limitation.
        doc_repo = SqlAlchemyDocumentRepository(session=db)
        project_docs, _ = await doc_repo.list_for_project(
            tenant_id=tenant_id,
            project_id=project_id,
            skip=0,
            limit=200,
        )

        orchestrator = CoherenceV2Orchestrator(
            evidence=EvidenceService(),
            conflict=ConflictService(),
            cat_agg=CategoryAggregator(),
            global_agg=GlobalAggregatorV2(),
        )
        conflict_candidates_by_category: dict[str, list[ConflictCandidate]] = {}
        for candidate in build_conflict_candidates(v1_result.finding_signals):
            conflict_candidates_by_category.setdefault(candidate.category, []).append(candidate)
        # #860: decided here, where the evaluation inputs are assembled -- no
        # authoritative structured budget-line source exists (the BOM table is
        # not budget truth), so BUDGET is applicable but unassessed.
        assessment_by_category, assessment_reason_by_category = structured_budget_assessment()
        # PC-2a.3: the categories v1 left unassessed for a source reason (declared unassessable,
        # or -- e.g. TIME -- whose only evidence source was unavailable because WBS dates are not
        # schedule authority) stay unassessed in v2 too: one evidence decision, reused, no second
        # read. A category v1 assessed from other valid evidence (contract dates) is not withheld.
        for category, reason in (withheld_categories or {}).items():
            assessment_by_category[category] = False
            assessment_reason_by_category.setdefault(category, reason)
        # An unassessed category is never scored, so its v1 findings are passed
        # only to stay visible (``available_rule_signals``) -- independent rules
        # such as retention / advance yield no conflict candidate. Assessed
        # categories keep their existing shadow inputs.
        unassessed_rule_signals: dict[str, list[tuple[str, float]]] = {}
        for signal in v1_result.finding_signals:
            category = str(signal.category).upper()
            if assessment_by_category.get(category, True) is False:
                unassessed_rule_signals.setdefault(category, []).append(
                    (signal.rule_id, float(signal.impact_score) * 100.0)
                )
        v2_payload = await orchestrator.run(
            project_id=project_id,
            evidence_inputs=ProjectEvidenceInputs(
                project_docs=project_docs,
                project_context={},
                rule_signals_by_category=unassessed_rule_signals,
                conflict_candidates_by_category=conflict_candidates_by_category,
                assessment_by_category=assessment_by_category,
                assessment_reason_by_category=assessment_reason_by_category,
            ),
        )

        v1_dict: dict[str, object] = {
            "coherence_score": v1_result.overall_score,
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "analysis_id": None,
        }
        runner = ShadowRunner()
        delta = runner.compare(v1_dict, v2_payload)
        runner.emit(
            delta,
            feature_flag_state={
                "coherence_v2_enabled": True,
                "coherence_v2_shadow_mode": True,
            },
        )
        await runner.persist(db=db, tenant_id=tenant_id, v2=v2_payload)
    except Exception:
        # The v1 write was committed before entering shadow mode.  Roll back
        # only the failed shadow transaction so the primary response remains
        # available and this session can complete cleanly.
        with suppress(Exception):
            await db.rollback()
        # Observability failures (including a local console encoder failure)
        # must not turn a best-effort shadow failure into a v1 API failure.
        with suppress(Exception):
            logger.exception("coherence_v2_shadow_evaluate_failed")


# Optional diagnostics endpoint (Task 7.4)
@router.post(
    "/evaluate/diagnostics",
    response_model=EnrichedCoherenceResult,
    summary="Evaluate with Full Diagnostics",
    description="""
    Same as /evaluate but always returns full diagnostic information.

    Includes:
    - finding_signals: All deterministic + LLM signals with impact scores
    - diagnostics: Detailed breakdown of scoring logic
    - cross_pairs: RAG-detected cross-document relationships
    - cost_usd: LLM API cost (if LLM evaluation was enabled)
    """,
)
async def evaluate_with_diagnostics(
    payload: CoherenceEvaluateRequest,
    db: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EnrichedCoherenceResult:
    """
    Evaluate project coherence with full diagnostic output.

    This is a convenience endpoint equivalent to POST /evaluate?include_diagnostics=true
    """
    result = await evaluate_project_coherence(
        payload=payload,
        include_diagnostics=True,
        db=db,
        current_user=current_user,
    )
    if not isinstance(result, EnrichedCoherenceResult):
        # include_diagnostics=True always yields the enriched variant; anything
        # else would fail this route's response_model, so fail loudly here.
        raise HTTPException(status_code=500, detail="Diagnostics result unavailable")
    return result


# ======================================================================
# COHERENCE DASHBOARD ENDPOINT (for TS-E2E-FLW-DOC-001)
# GREEN PHASE: Minimal "Fake It" implementation
# ======================================================================


@dashboard_router.get(
    "/{project_id}",
    response_model=DashboardSummary,
    summary="Get Coherence Dashboard",
    description="""
    Returns coherence dashboard data for a project.
    Derived from the latest Analysis or CoherenceResult records.
    """,
)
async def get_coherence_dashboard(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    flags_service: TenantFlagsService = Depends(get_flags_service),
) -> DashboardSummary:
    """
    Get coherence dashboard for project.
    Prioritizes the latest completed Analysis, then falls back to CoherenceResult,
    and finally to Project baseline data.
    """
    tenant_id = current_user.tenant_id

    # 1. Fetch Project data
    project_result = await db.execute(
        select(
            ProjectORM.id,
            ProjectORM.tenant_id,
            ProjectORM.coherence_score,
            ProjectORM.last_analysis_at,
            ProjectORM.updated_at,
        ).where(
            ProjectORM.id == project_id,
            ProjectORM.tenant_id == tenant_id,
        )
    )
    project = project_result.one_or_none()

    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    # 2. Optimized counts and latest timestamps
    document_count_result = await db.execute(
        select(func.count(DocumentORM.id))
        .where(DocumentORM.project_id == project_id)
    )
    document_count = document_count_result.scalar() or 0

    alert_count_result = await db.execute(
        select(func.count(AlertORM.id))
        .where(AlertORM.project_id == project_id)
    )
    alert_count = alert_count_result.scalar() or 0

    # Fetch latest completed analysis
    latest_analysis_result = await db.execute(
        select(
            Analysis.coherence_score,
            Analysis.coherence_breakdown,
            Analysis.source_artifact_id,
            Analysis.alerts_count,
            Analysis.completed_at,
            Analysis.updated_at,
        )
        .where(
            Analysis.project_id == project_id,
            cast(Analysis.status, String).ilike(AnalysisStatus.COMPLETED.value),
            # ADR-034 run receipt is not a trusted score snapshot.
            Analysis.result_json["selective_review"]["kind"].astext.is_distinct_from("provisional_run"),
        )
        .order_by(Analysis.completed_at.desc().nullslast(), Analysis.created_at.desc())
        .limit(1)
    )
    latest_analysis = latest_analysis_result.one_or_none()

    # Fetch latest coherence result
    coherence_result_data = await db.execute(
        select(
            CoherenceResultORM.global_score,
            CoherenceResultORM.category_scores,
            CoherenceResultORM.alerts,
            CoherenceResultORM.calculated_at,
            CoherenceResultORM.score_version,
            CoherenceResultORM.score_reason,
            CoherenceResultORM.score_missing_dimensions,
        )
        .where(CoherenceResultORM.project_id == project_id)
        .order_by(CoherenceResultORM.calculated_at.desc())
        .limit(1)
    )
    coherence_result = coherence_result_data.one_or_none()

    # Fetch latest metadata for last_updated
    latest_doc_at_result = await db.execute(
        select(func.max(DocumentORM.updated_at))
        .where(DocumentORM.project_id == project_id)
    )
    latest_doc_at = latest_doc_at_result.scalar()

    latest_alert_at_result = await db.execute(
        select(func.max(AlertORM.updated_at))
        .where(AlertORM.project_id == project_id)
    )
    latest_alert_at = latest_alert_at_result.scalar()

    # The dashboard shows ONE generation of the project's Coherence: the score, its sub-scores and the
    # alert count come from the same snapshot (a completed Analysis or the latest /coherence/evaluate
    # CoherenceResult). Mixing them showed "score 90" (an old Analysis) beside "2 alerts" (a newer
    # evaluate that scored 60). Timestamps are compared as UTC (naive values are UTC by contract); a
    # snapshot without a usable timestamp never displaces the other (Analysis stays the tie-break).
    analysis_at = _normalize_utc_datetime(
        (latest_analysis.updated_at or latest_analysis.completed_at)
        if latest_analysis is not None
        else None
    )
    result_at = _normalize_utc_datetime(
        coherence_result.calculated_at if coherence_result is not None else None
    )
    analysis_scored = latest_analysis is not None and latest_analysis.coherence_score is not None
    # A persisted result carries a numeric score only when the evidence supported one; one marked as
    # insufficient evidence has no score to show and is never the snapshot.
    result_scored = coherence_result is not None and not (
        coherence_result.score_reason or ""
    ).startswith("insufficient")
    snapshot: str | None = None
    if analysis_scored and result_scored:
        result_is_newer = (
            analysis_at is not None and result_at is not None and result_at > analysis_at
        )
        snapshot = "result" if result_is_newer else "analysis"
    elif analysis_scored:
        snapshot = "analysis"
    elif result_scored:
        snapshot = "result"

    sub_scores = _empty_sub_scores()
    global_score: float | None = None
    if snapshot == "analysis" and latest_analysis is not None:
        global_score = latest_analysis.coherence_score
        sub_scores = _normalized_sub_scores(latest_analysis.coherence_breakdown)
    elif snapshot == "result" and coherence_result is not None:
        global_score = coherence_result.global_score
        sub_scores = _normalized_sub_scores(coherence_result.category_scores)

    # Counts are never read as zero when unknown: an Analysis count is a stored integer, a result's
    # count is its alert list; an /evaluate with insufficient evidence that reported no alerts says
    # nothing about the alerts an earlier Analysis found.
    analysis_count = latest_analysis.alerts_count if latest_analysis is not None else None
    result_count: int | None = None
    if coherence_result is not None and coherence_result.alerts is not None:
        result_alerts = len(coherence_result.alerts)
        evidence_insufficient = (coherence_result.score_reason or "").startswith("insufficient")
        if result_alerts > 0 or not evidence_insufficient:
            result_count = result_alerts
    if snapshot == "analysis" and analysis_count is not None:
        alert_count = analysis_count
    elif snapshot == "result" and result_count is not None:
        alert_count = result_count
    elif snapshot is None:
        # No scored snapshot: report the most recent source that knows its count.
        if analysis_count is not None and result_count is not None:
            result_is_newer = (
                analysis_at is not None and result_at is not None and result_at > analysis_at
            )
            alert_count = result_count if result_is_newer else analysis_count
        elif analysis_count is not None:
            alert_count = analysis_count
        elif result_count is not None:
            alert_count = result_count

    # Calculate last_updated timestamp
    candidates = [
        latest_analysis.completed_at if latest_analysis else None,
        latest_analysis.updated_at if latest_analysis else None,
        coherence_result.calculated_at if coherence_result else None,
        project.last_analysis_at,
        latest_doc_at,
        latest_alert_at,
        project.updated_at,
    ]
    normalized_candidates = [
        normalized
        for candidate in candidates
        if (normalized := _normalize_utc_datetime(candidate)) is not None
    ]
    last_updated = max(normalized_candidates, default=datetime.now(UTC))

    # Score metadata describes the score that is shown. It comes from the selected /evaluate result,
    # or from the latest result when no score is shown at all (it then says why: withheld, which
    # dimensions are missing). Never from a result other than the one the score belongs to: an
    # Analysis or a Project baseline score has no such metadata, so it is reported as unknown.
    metadata_source = (
        coherence_result
        if snapshot == "result" or (snapshot is None and global_score is None)
        else None
    )
    withheld = None
    if snapshot is None and global_score is None:
        # No Score is shown. A scoreless /evaluate persists no CoherenceResult, so its reason is read from the
        # withheld-evaluation record when that evaluation is the newest knowledge about this project.
        withheld = await latest_withheld_evaluation(db, project_id=project_id, tenant_id=tenant_id)
        if withheld is not None and result_at is not None:
            withheld_at = _normalize_utc_datetime(withheld.evaluated_at)
            if withheld_at is not None and withheld_at <= result_at:
                withheld = None  # a newer persisted result already speaks for the project

    summary = DashboardSummary(
        project_id=str(project_id),
        tenant_id=str(tenant_id),
        global_score=global_score,
        coherence_score=global_score,
        sub_scores=sub_scores,
        weights_used=COHERENCE_WEIGHTS,
        alert_count=alert_count,
        document_count=document_count,
        methodology_version="3.0",
        score_version=(
            withheld.score_version if withheld else (metadata_source.score_version if metadata_source else None)
        ),
        score_reason=(
            withheld.reason if withheld else (metadata_source.score_reason if metadata_source else None)
        ),
        score_missing_dimensions=(
            withheld.missing_dimensions
            if withheld
            else (metadata_source.score_missing_dimensions if metadata_source else None)
        ),
        last_updated=last_updated,
        categories_v2=None,
    )

    # S3: the early /coherence/evaluate guard returns contract_pending_approval
    # without persisting a scored CoherenceResult. The dashboard is a separate
    # GET and must independently derive the same trust state. Otherwise an old
    # Analysis or project baseline can present a numeric Score to a user whose
    # only current contract is not approved. The current_revision_lateral query
    # distinguishes an unapproved first revision from an already trusted A with
    # a proposed B: the latter retains A's canonical authority.
    contract_reason = (
        await _contract_withheld_reason(db, project_id, tenant_id)
        if document_count and await _contracts_awaiting_approval(db, project_id, tenant_id)
        else None
    )
    if contract_reason is not None:
        summary = summary.model_copy(
            update={
                "global_score": None,
                "coherence_score": None,
                "sub_scores": _empty_sub_scores(),
                "score_version": None,
                "score_reason": contract_reason,
                "score_missing_dimensions": sorted(_CATEGORY_KEYWORDS),
            }
        )
    elif await _b1_triad_incomplete(db, project_id):
        # JV1 B1: Coherence relates contract, budget and schedule. Without the triad it is
        # unavailable (null), never a number and never 0; Exposure is a separate signal.
        summary = summary.model_copy(update={
            "global_score": None, "coherence_score": None, "sub_scores": _empty_sub_scores(),
            "score_version": None, "score_reason": "triad_incomplete",
            "score_missing_dimensions": sorted(_CATEGORY_KEYWORDS),
        })
    elif summary.global_score is None and not summary.score_reason:
        # Nothing was ever evaluated (no snapshot, no withheld evaluation): say so instead of staying silent,
        # and never let that silence read as "evaluated, and zero".
        summary = summary.model_copy(update={"score_reason": NOT_EVALUATED})

    # For A17, only a persisted outcome of the exact approved revision can
    # speak for the current Score. GET never runs the A17 evaluator.
    from src.coherence.application.approved_evaluation import dashboard_evaluation
    from src.coherence.application.project_exposure import MEMBER, attach_exposure

    approval, evaluated, withheld_approval = await dashboard_evaluation(db, project_id, tenant_id)
    if approval is not None:
        stale = evaluated is None and withheld_approval is None
        score = evaluated.global_score if evaluated is not None and contract_reason is None else None
        summary = summary.model_copy(update={
            "evaluation_is_stale": stale,
            "global_score": score, "coherence_score": score, "trusted_score": score,
            "sub_scores": _normalized_sub_scores(evaluated.category_scores)
            if score is not None and evaluated is not None else _empty_sub_scores(),
            "score_version": evaluated.score_version if score is not None and evaluated is not None
            else (withheld_approval.score_version if withheld_approval else None),
            "score_reason": contract_reason or (
                evaluated.score_reason if evaluated is not None else
                (withheld_approval.reason if withheld_approval else NOT_EVALUATED)
            ),
            "score_missing_dimensions": evaluated.score_missing_dimensions
            if score is not None and evaluated is not None
            else (withheld_approval.missing_dimensions if withheld_approval else sorted(_CATEGORY_KEYWORDS)),
            "alert_count": len(evaluated.alerts) if score is not None and evaluated is not None else summary.alert_count,
        })
        stored = (evaluated.scoring_snapshot or {}).get(MEMBER) if evaluated is not None else (
            withheld_approval.exposure if withheld_approval else None
        )
        summary = await attach_exposure(summary, db, project_id, tenant_id, stored=stored, approved=True)
        # A17 never calculates a score or projection inside this GET.
        return await _with_auto_accept_label(
            await _attach_trusted_projection(summary, project_id, tenant_id, db, evaluate_pending=False),
            project_id, tenant_id, db,
        )

    summary = await attach_exposure(summary, db, project_id, tenant_id)
    # Existing projection for projects without an A17 approval.
    summary = await _attach_trusted_projection(summary, project_id, tenant_id, db)

    v2_enabled = await _v2_enabled_for(tenant_id, flags_service)
    return await _with_auto_accept_label(
        await _maybe_add_v2_dashboard(summary, project_id, last_updated, v2_enabled=v2_enabled, db=db),
        project_id, tenant_id, db,
    )



async def _b1_triad_incomplete(db: AsyncSession, project_id: UUID) -> bool:
    """True for a B1 (selective review) project that lacks contract, budget or schedule."""
    from src.analysis.domain.selective_review import enabled

    if not enabled():
        return False
    present = {
        getattr(kind, "value", kind)
        for kind in (await db.execute(
            select(DocumentORM.document_type).where(DocumentORM.project_id == project_id).distinct()
        )).scalars().all()
    }
    return not {"contract", "budget", "schedule"} <= present


async def _with_auto_accept_label(
    summary: DashboardSummary, project_id: UUID, tenant_id: UUID, db: AsyncSession,
) -> DashboardSummary:
    """ADR-034 Enmienda 1: Coherence/Health reading C2Pro-accepted findings must say so.

    Additive and read-only; a failed read degrades to the unlabeled summary.
    """
    from src.analysis.domain.selective_review import AUTO_ACCEPT_LABEL, enabled

    if not enabled():
        return summary
    try:
        from src.analysis.application.selective_review_adapters import (
            count_auto_accepted_in_trusted,
        )

        async with db.begin_nested():
            count = await count_auto_accepted_in_trusted(db, tenant=tenant_id, project=project_id)
    except Exception:
        return summary
    if count <= 0:
        return summary
    return summary.model_copy(update={
        "includes_auto_accepted": True, "includes_auto_accepted_label": AUTO_ACCEPT_LABEL,
    })


_PROJECTABLE_SCORE_VERSIONS = {"coherence-v1", "coherence-v2"}


async def _attach_trusted_projection(
    summary: DashboardSummary,
    project_id: UUID,
    tenant_id: UUID,
    db: AsyncSession,
    *, evaluate_pending: bool = True,
) -> DashboardSummary:
    """#714: add the provisional pending-review projection (additive only).

    baseline = canonical ProjectGraph evaluation of the trusted artifacts;
    projected = the same evaluation with every ACTIONABLE pending proposal
    (bound to an awaiting review) substituted. The trusted fields are never
    altered here, and a failure degrades to ``projection_status='unavailable'``
    rather than hiding the trusted score.
    """
    from src.analysis.adapters.graph.project_graph import (
        evaluate_artifact_set,
        is_coherence_llm_enabled,
    )
    from src.analysis.adapters.persistence.document_artifact_repository import (
        SqlAlchemyDocumentArtifactRepository,
    )
    from src.analysis.adapters.persistence.risk_source_clause_binding import (
        load_trusted_risk_source_clause_ids,
    )
    from src.coherence.application.trusted_projection import project_pending_coherence
    from src.core.tenants.types import require_tenant_id

    base: DashboardSummary = summary.model_copy(update={"trusted_score": summary.coherence_score})
    try:
        repo = SqlAlchemyDocumentArtifactRepository(db)
        scoped = require_tenant_id(str(tenant_id))
        # Savepoint: a failed read must not abort the request transaction
        # that the remaining dashboard reads still use.
        async with db.begin_nested():
            pending = await repo.list_pending_candidates(project_id=project_id, tenant_id=scoped)
            if not evaluate_pending:
                return _copy(base, {"pending_review_count": len(pending),
                                    "projection_status": "unavailable" if pending else "none",
                                    "projection_reason": "evaluation_pending" if pending else None})
            trusted = (
                await repo.list_trusted_for_project(project_id=project_id, tenant_id=scoped)
                if pending
                else []
            )
        llm_on = await is_coherence_llm_enabled(scoped) if pending else False

        async def _evaluate(artifacts: list[Any]) -> Any:
            # Use exactly the production revision-bound, tenant-scoped resolver.
            # An empty/error binding never grants scoring authority to proposals.
            binding = await load_trusted_risk_source_clause_ids(
                db, tenant_id=scoped, project_id=project_id,
                artifacts=artifacts, strict_on_error=True,
            )
            return await evaluate_artifact_set(
                artifacts, project_id=project_id, tenant_id=scoped, llm_on=llm_on,
                risk_source_clause_ids=binding,
                risk_source_binding_status="AVAILABLE" if binding else "EMPTY",
            )

        projection = await project_pending_coherence(
            trusted_artifacts=trusted,
            pending=pending,
            evaluate=_evaluate,
            trusted_score_version=summary.score_version,
        )
    except Exception:  # noqa: BLE001 - never block trusted visibility
        logger.warning(
            "coherence_projection_unavailable", project_id=str(project_id), exc_info=True
        )
        return _copy(
            base,
            {"projection_status": "unavailable", "projection_reason": "projection_read_failed"},
        )

    version = projection.projection_score_version
    if version is not None and version not in _PROJECTABLE_SCORE_VERSIONS:
        return _copy(
            base,
            {
                "pending_review_count": projection.pending_review_count,
                "projection_status": "unavailable",
                "projection_reason": "unknown_score_version",
            },
        )
    return _copy(
        base,
        {
            "projection_baseline_score": projection.baseline_score,
            "projected_score": projection.projected_score,
            "projected_delta": projection.projected_delta,
            "projection_baseline_sub_scores": projection.projection_baseline_sub_scores,
            "projected_sub_scores": projection.projected_sub_scores,
            "pending_review_count": projection.pending_review_count,
            "projection_score_version": version,
            "projection_status": projection.status.value,
            "projection_reason": projection.reason,
        },
    )


def _copy(summary: DashboardSummary, update: dict[str, Any]) -> DashboardSummary:
    copied: DashboardSummary = summary.model_copy(update=update)
    return copied


async def _maybe_add_v2_dashboard(
    summary: DashboardSummary,
    project_id: UUID,
    last_updated: datetime,
    *,
    v2_enabled: bool,
    db: AsyncSession,
) -> DashboardSummary:
    """Attach additive ECOA v2 dashboard data when enabled; v1 remains fail-closed.

    Resolution order (when v2_enabled=True):
    1. Latest row in ``coherence_v2_shadow`` — real orchestrator output.
    2. ``adapt_v1_dashboard()`` fallback when no shadow row exists yet.
    """
    try:
        if v2_enabled:
            from src.coherence.adapters.persistence.models import CoherenceV2ShadowORM
            from src.coherence.application.dtos.coherence_v2_dtos import (
                CategoryV2,
                CoherenceV2Payload,
                GlobalV2,
            )

            shadow_row = (
                await db.execute(
                    select(CoherenceV2ShadowORM)
                    .where(CoherenceV2ShadowORM.project_id == project_id)
                    .order_by(CoherenceV2ShadowORM.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            if shadow_row is not None:
                # Real evidence-based v2 data from the shadow orchestrator.
                # Cast status str→Literal: the ORM column is str, but values are
                # always written by CoherenceV2Payload which enforces the Literal.
                from typing import Literal
                from typing import cast as _cast

                _GlobalV2Status = Literal[
                    "scored", "partial", "insufficient_active_weight", "pending_documents"
                ]
                v2_payload = CoherenceV2Payload(
                    project_id=project_id,
                    version="coherence-v2",
                    generated_at=shadow_row.created_at,
                    **{
                        "global": GlobalV2(
                            coherence_score=shadow_row.coherence_score,
                            completeness_score=shadow_row.completeness_score,
                            technical_reliability_index=shadow_row.technical_reliability_index,
                            status=_cast(_GlobalV2Status, shadow_row.status),
                            score_reason=shadow_row.score_reason,
                            active_weight=shadow_row.active_weight,
                        )
                    },
                    categories=[CategoryV2(**cat) for cat in shadow_row.categories_v2],
                )
                logger.info(
                    "coherence_v2_dashboard_from_shadow",
                    project_id=str(project_id),
                    shadow_id=str(shadow_row.id),
                    status=shadow_row.status,
                )
            else:
                from src.coherence.adapters.v1_to_v2 import adapt_v1_dashboard

                v2_payload = adapt_v1_dashboard(
                    summary.model_dump(),
                    project_id=project_id,
                    generated_at=last_updated,
                )
                logger.debug(
                    "coherence_v2_dashboard_adapted_from_v1",
                    project_id=str(project_id),
                )

            summary = summary.model_copy(update={"categories_v2": v2_payload})
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        logger.exception("coherence_v2_adapter_failed")

    return summary
