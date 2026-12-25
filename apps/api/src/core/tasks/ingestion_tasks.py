"""
C2Pro - Asynchronous Ingestion Tasks

This module defines Celery tasks related to document ingestion and processing.
These tasks are designed to run in the background, decoupled from the main
API request/response cycle.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import logging
import re
import threading
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from src.analysis.adapters.graph.review_lineage import (
    claim_review_lineage_for_current_attempt,
)
from src.analysis.adapters.graph.workflow import close_checkpointer_resources
from src.analysis.domain.n4_failure_kinds import N4_COVERAGE_SCHEMA_VERSION, N4FailureKind
from src.analysis.factories.orchestrator_factory import AnalysisOrchestratorFactory
from src.budget_forecast.bc3_ingestion import stage_parsed_bc3_budget
from src.core import checkpoint_lineage, processing_authority
from src.core.database import close_db, get_raw_session, independent_raw_session, init_db
from src.core.dlq.dlq_service import DLQService
from src.core.processing_authority import (
    ProcessingAuthority,
    ProcessingAuthorityLost,
    ProcessingPhase,
    ProcessingStage,
)
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app
from src.core.tasks.queues import (
    ANALYSIS_LIMITS,
    INGESTION_LIMITS,
    QUEUE_ANALYSIS,
    QUEUE_INGESTION,
)
from src.core.tasks.time_limits import (
    PROCESSING_TIME_LIMIT_CODE,
    PROCESSING_TIME_LIMIT_MESSAGE_ES,
    TIME_LIMIT_ERRORS,
    ProcessingTimeLimitExceeded,
    SoftTimeLimitExceeded,
)
from src.core.tenants.types import TenantId, require_tenant_id
from src.documents.adapters.extraction.documents_entity_extraction_service import (
    DocumentsEntityExtractionService,
)
from src.documents.adapters.parsers.bc3_file_parser import BC3FileParser
from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser
from src.documents.adapters.persistence.sqlalchemy_document_repository import (
    SqlAlchemyDocumentRepository,
)
from src.documents.adapters.rag.sqlalchemy_rag_ingestion_service import (
    SqlAlchemyRagIngestionService,
)
from src.documents.adapters.storage.factory import build_storage_service
from src.documents.application.budget_stated_total import record_revision_stated_total
from src.documents.application.document_coverage import (
    append_document_coverage_omissions,
    build_n12_source_attestation,
    record_revision_document_coverage,
    record_revision_parsed_text_digest,
)
from src.documents.application.document_source import (
    REVISION_HASH_MISMATCH,
    RevisionSourceError,
    fetch_source_file,
    parse_rag_source,
    rag_source_proof,
    resolve_source_revision,
)
from src.documents.application.page_span_lineage import (
    read_a9_physical_page_map,
    read_revision_page_spans,
    record_revision_page_spans,
)
from src.documents.application.parse_document_use_case import (
    _extract_budget_currencies,
    _extract_budget_stated_total,
)
from src.documents.application.revision_clauses import persist_revision_clauses
from src.documents.application.schedule_planned_finish import (
    METADATA_KEY as SCHEDULE_PLANNED_FINISH_KEY,
)
from src.documents.application.schedule_planned_finish import extract_schedule_planned_finish
from src.documents.application.structured_source_units import stage_structured_source_units
from src.documents.application.technical_requirement_clauses import (
    extract_technical_requirement_clauses,
    technical_requirement_coverage_omissions,
)
from src.documents.application.trigger_document_analysis_use_case import (
    TriggerDocumentAnalysisUseCase,
)
from src.documents.domain.contract_clause_reader import (
    infer_clause_type_name,
    penalty_rate_and_cap,
)
from src.documents.domain.models import Clause, ClauseType, DocumentStatus, DocumentType
from src.documents.domain.upload_policy import (
    WBS_ANALYSIS_EXCLUDED_DETAIL,
    is_analysis_excluded,
    is_health_schedule_csv,
)
from src.documents.ports.rag_ingestion_service import RagIngestionOutcome
from src.stakeholders.adapters.persistence.sqlalchemy_stakeholder_repository import (
    SqlAlchemyStakeholderRepository,
)
from src.stakeholders.application.create_stakeholder_use_case import CreateStakeholderUseCase
from src.temporal.adapters.persistence.document_revision_repository import (
    SqlAlchemyDocumentRevisionRepository,
)
from src.temporal.adapters.persistence.project_event_repository import (
    SqlAlchemyProjectEventRepository,
)
from src.temporal.application.change_projection import build_revision_processing_failed_event
from src.temporal.application.revision_change_orchestrator import (
    build_revision_analysis_events,
    snapshot_clauses_for_revision,
)
from src.temporal.domain.document_revision import DocumentRevision

logger = logging.getLogger(__name__)

RAG_READINESS_MAX_RETRIES = 3
PROCESSING_HEARTBEAT_INTERVAL_SECONDS = 60

async def _document_processing_heartbeat_loop(
    *,
    authority: ProcessingAuthority,
    interval_seconds: float = PROCESSING_HEARTBEAT_INTERVAL_SECONDS,
    session_context: Any = None,
) -> None:
    """Renew this attempt's DB-clock lease while the worker is alive.

    #711: a heartbeat renews only the EXACT attempt (attempt, owner token,
    fence, revision, generation, stage) and only while its lease is still
    valid. Once it is refused, authority is gone: stop renewing. The worker's
    fenced writes fail closed on their own; heartbeat freshness is never
    authority by itself.
    """
    session_context = session_context or get_raw_session
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with session_context() as heartbeat_session:
                renewed = await processing_authority.heartbeat(heartbeat_session, authority)
                if renewed:
                    await heartbeat_session.commit()
                else:
                    await heartbeat_session.rollback()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Primary processing remains authoritative; a failed heartbeat is
            # observable but must not mask the task's real outcome.
            logger.exception(
                "document_processing_heartbeat_failed",
                extra={
                    "document_id": str(authority.document_id),
                    "fencing_token": authority.fencing_token,
                },
            )
            continue
        if not renewed:
            logger.warning(
                "document_processing_authority_lost",
                extra={
                    "document_id": str(authority.document_id),
                    "stage": authority.stage.value,
                    "fencing_token": authority.fencing_token,
                },
            )
            return


class _ProcessingHeartbeat:
    """Independent event loop and DB connections; never borrow the worker pool."""

    def __init__(self, authority: ProcessingAuthority) -> None:
        self.authority = authority
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._thread = threading.Thread(target=self._run, name="processing-heartbeat")
        self._thread.start()

    def _run(self) -> None:
        async def run() -> None:
            with self._lock:
                if self._stop.is_set():
                    return
                self._loop = asyncio.get_running_loop()
                task = asyncio.create_task(_document_processing_heartbeat_loop(
                    authority=self.authority, session_context=independent_raw_session,
                ))
                self._task = task
            try:
                # The child's cancellation (stop()) is the normal exit and is
                # collected here; cancellation of this coroutine still propagates.
                await asyncio.gather(task, return_exceptions=True)
            finally:
                with self._lock:
                    self._loop = None
                    self._task = None

        try:
            asyncio.run(run())
        except Exception:
            logger.exception("document_processing_heartbeat_thread_failed")

    async def stop(self) -> None:
        with self._lock:
            self._stop.set()
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)
        await asyncio.to_thread(self._thread.join)


async def _stop_processing_heartbeat(heartbeat: _ProcessingHeartbeat) -> None:
    await heartbeat.stop()


def _build_text_block_index(text_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build offset + coordinate-space index for flattened parsed text.

    Offsets correspond to the exact string produced by joining blocks with
    "\n\n". PyMuPDF/OCR bboxes are absolute PDF-page coordinates; a future
    producer may explicitly declare normalized geometry.
    """
    index: list[dict[str, Any]] = []
    pos = 0
    for i, block in enumerate(text_blocks):
        txt = block.get("text", "") if isinstance(block.get("text"), str) else ""
        start = pos
        end = start + len(txt)
        raw_bbox = block.get("bbox")
        has_bbox = isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4
        explicit_normalized = block.get("normalized")
        index.append(
            {
                "start_offset": start,
                "end_offset": end,
                "page": block.get("page"),
                "bbox": raw_bbox,
                "normalized": (
                    explicit_normalized
                    if isinstance(explicit_normalized, bool)
                    else False
                )
                if has_bbox
                else False,
                "text": txt,
                "ocr": block.get("ocr") is True,
            }
        )
        pos = end
        if i < len(text_blocks) - 1:
            pos += 2
    return index


@dataclass
class _TaskProgress:
    """What a task has durably claimed so far, readable after a time limit.

    ``SoftTimeLimitExceeded`` is delivered as a signal, so it can unwind the
    event loop from OUTSIDE the coroutine that owns the processing grant. The
    sync task wrapper then needs the grant (and revision) to record the failure
    through the same fenced path, hence this holder. It travels in a
    ContextVar so the coroutine signatures stay unchanged.
    """

    tenant_id: TenantId | None = None
    grant: ProcessingAuthority | None = None
    source_revision: DocumentRevision | None = None
    failure_recorded: bool = False


_TASK_PROGRESS: contextvars.ContextVar[_TaskProgress | None] = contextvars.ContextVar(
    "c2pro_document_task_progress", default=None
)


def _note_progress(**fields: Any) -> None:
    progress = _TASK_PROGRESS.get()
    if progress is None:
        return
    for name, value in fields.items():
        setattr(progress, name, value)


def _temporal_failure_code(error: Exception) -> str:
    """Return a stable safe code; raw errors can contain storage/provider data."""
    if isinstance(error, RevisionSourceError) and str(error) == REVISION_HASH_MISMATCH:
        return "immutable_blob_hash_mismatch"
    return "analysis_processing_failed"


class RagChunksUnavailableError(RuntimeError):
    """TS-UD-OPS-DOCFLOW-B-001: analysis must not run before RAG evidence commits."""

file_parser = CompositeFileParser(
    bc3_parser=BC3FileParser(),
    excel_parser=ExcelFileParser(),
    pdf_parser=PDFFileParser(),
)


@celery_app.task(name="handle_failed_task")
def handle_failed_task(**kwargs: Any) -> dict[str, Any]:
    """Compatibility task for deferred failure handling."""
    return kwargs


def _build_processing_details(extraction_summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "processing_stage": "parsed_pending_analysis",
        "analysis_status": "queued",
        "status_detail": (
            "Document parsing and downstream extraction completed. Analysis orchestration queued."
        ),
        "extraction_summary": extraction_summary,
    }


def _infer_contract_clause_type(text: str) -> ClauseType:
    """Clause type from the per-language term tables (``contract_clause_lexicon``), not from code."""
    name = infer_clause_type_name(text)
    return ClauseType[name] if name else ClauseType.OTHER


def _parse_money_number(raw: str) -> float | None:
    if not raw:
        return None
    compact = raw.replace(" ", "")
    if "," in compact and "." in compact:
        if compact.rfind(",") > compact.rfind("."):
            normalized = compact.replace(".", "").replace(",", ".")
        else:
            normalized = compact.replace(",", "")
    elif "," in compact:
        left, right = compact.rsplit(",", 1)
        if len(right) in {1, 2}:
            normalized = f"{left.replace(',', '')}.{right}"
        else:
            normalized = compact.replace(",", "")
    else:
        parts = compact.split(".")
        if len(parts) > 2 and all(len(part) == 3 for part in parts[1:]):
            normalized = compact.replace(".", "")
        else:
            normalized = compact
    try:
        return float(normalized)
    except ValueError:
        return None


def _extract_numeric_money(text: str) -> float | None:
    match = re.search(
        r"(?:eur|€)\s*(\d[\d.,]*)|(\d[\d.,]*)\s*(?:eur|€)", text, re.IGNORECASE
    )
    if not match:
        return None
    return _parse_money_number(match.group(1) or match.group(2) or "")


_CONTRACT_LABEL_RE = re.compile(
    r"(?:"
    # Spanish
    r"presupuesto\s+base(?:\s+de\s+licitaci[oó]n)?|"
    r"importe\s+(?:del\s+)?contrato|"
    r"precio\s+(?:del\s+)?contrato|"
    r"valor\s+(?:estimado\s+)?(?:del\s+)?contrato|"
    r"importe\s+de\s+adjudicaci[oó]n|"
    # English
    r"(?:total\s+)?contract\s+(?:price|value|sum|amount)|"
    r"lump\s+sum\s+(?:contract\s+)?(?:price|value|amount)?|"
    r"award(?:ed)?\s+(?:contract\s+)?(?:price|value|sum|amount)"
    r")",
    re.IGNORECASE,
)

_CRORE_LAKH_RE = re.compile(r"\s*(crore|cr\.?|lakhs?|lac)\b", re.IGNORECASE)


# End the token on a digit: sentence punctuation is not part of the amount.
_CONTRACT_MONEY_NUMBER = r"\d(?:[\d,.]*\d)?"
_CONTRACT_INR_AMOUNT = re.compile(rf"(?:₹|Rs\.?\s*|INR\s*)({_CONTRACT_MONEY_NUMBER})", re.I)
_CONTRACT_FIRST_AMOUNT = re.compile(rf"(?<![\d₹])({_CONTRACT_MONEY_NUMBER})")
_CONTRACT_MONEY_SENTENCE = re.compile(r"(?<!\bRs\.)(?<!\bU\.S\.)(?<=[.!?])\s+", re.I)


def _extract_contract_base_total(text: str) -> tuple[float, str] | None:
    """Largest labelled amount and the same source statement that names it."""
    candidates: list[tuple[float, str]] = []
    for sentence in _CONTRACT_MONEY_SENTENCE.split(text):
        for label in _CONTRACT_LABEL_RE.finditer(sentence):
            window = sentence[label.end():label.end() + 250]
            match = _CONTRACT_INR_AMOUNT.search(window) or _CONTRACT_FIRST_AMOUNT.search(window)
            if match is None:
                continue
            amount = _parse_money_number(match.group(1))
            if amount is None:
                continue
            if scale := _CRORE_LAKH_RE.match(window[match.end():]):
                multiplier = 1e7 if scale.group(1).lower().startswith("cr") else 1e5
                candidates.append((amount * multiplier, sentence))
            elif amount > 10_000:
                candidates.append((amount, sentence))
    return max(candidates, key=lambda candidate: candidate[0], default=None)


def _detect_contract_currency(text: str) -> str:
    """Return 'INR' if text contains INR markers, else 'EUR'."""
    if re.search(
        r"₹|Rs\.?\s*\d|\bINR\b|\brupee\b|\bcrore\b|\blakh\b", text, re.IGNORECASE
    ):
        return "INR"
    return "EUR"


_EXPLICIT_CURRENCY_MARKERS = (
    ("INR", re.compile(r"(?i:₹|\bINR\b|\brupees?\b|\bcrores?\b|\blakhs?\b)|\bRs\.?\s*\d")),
    ("EUR", re.compile(r"(?i:€|\bEUR\b|\beuros?\b)")),
    ("USD", re.compile(r"(?i:US\$|\bUSD\b|\bU\.S\. dollars?\b)")),
    ("GBP", re.compile(r"(?i:£|\bGBP\b|\bpounds? sterling\b)")),
)


def _contract_currency_evidence(text: str, parsed_text: str) -> tuple[str, str]:
    """Currency of a contract amount and whether the source states it.

    "explicit" only when the clause (or else the whole document) names exactly
    one currency. Otherwise the legacy EUR/INR guess is kept but marked
    "ambiguous" or "default", so it is never used as denomination evidence.
    """
    for source in (text, parsed_text):
        found = {code for code, marker in _EXPLICIT_CURRENCY_MARKERS if marker.search(source)}
        if len(found) == 1:
            return found.pop(), "explicit"
        if found:
            return _detect_contract_currency(f"{text} {parsed_text}"), "ambiguous"
    return _detect_contract_currency(f"{text} {parsed_text}"), "default"


def _extract_days(text: str) -> int | None:
    match = re.search(r"(\d+)\s*(?:days?|días)", text, re.IGNORECASE)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _extract_months(text: str) -> int | None:
    match = re.search(r"(\d+)\s*(?:months?|mes(?:es)?)", text, re.IGNORECASE)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


# Terms that mark a coherence category regardless of the inferred clause_type. A
# clause-sized chunk usually spans several topics, so category coverage is derived
# from the text, not only from a single dominant type.
_CLAUSE_KEYWORD_CATEGORIES: dict[str, tuple[str, ...]] = {
    "SCOPE": ("objeto", "obras", "alcance", "prestaci", "scope", "deliverable", "work"),
    "TIME": ("plazo", "deadline", "schedule", "milestone", "completion", "duraci", "entrega", "cronograma"),
    "BUDGET": ("precio", "importe", "presupuesto", "coste", "pago", "payment", "budget", "euros", "€"),
    "LEGAL": ("penal", "clausula", "cláusula", "ley", "law", "responsab", "garant", "warranty", "obligaci"),
    "QUALITY": ("calidad", "quality", "inspecci", "inspection", "testing", "ensayo", "norma"),
    "TECHNICAL": ("tecnic", "técnic", "technical", "especificac", "specification", "material"),
}


def _contract_affected_categories(clause_type: ClauseType, text: str) -> list[str]:
    lowered = text.lower()
    categories: list[str] = []

    if clause_type == ClauseType.PENALTY:
        categories.extend(["LEGAL", "TIME"])
        if "%" in text or "penalt" in lowered:
            categories.append("BUDGET")
    elif clause_type == ClauseType.PAYMENT:
        categories.extend(["BUDGET", "LEGAL"])
        if any(term in lowered for term in ["milestone", "certified", "acceptance"]):
            categories.append("TIME")
    elif clause_type == ClauseType.WARRANTY:
        categories.extend(["LEGAL", "QUALITY"])
        if any(term in lowered for term in ["technical", "specification", "performance"]):
            categories.append("TECHNICAL")
    elif clause_type == ClauseType.SCOPE:
        categories.extend(["SCOPE"])
        if any(term in lowered for term in ["material", "specification", "technical"]):
            categories.append("TECHNICAL")
        if any(term in lowered for term in ["inspection", "testing", "acceptance"]):
            categories.append("QUALITY")
    elif clause_type == ClauseType.DELIVERY:
        categories.extend(["TIME", "SCOPE"])
    else:
        categories.append("LEGAL")

    for category, terms in _CLAUSE_KEYWORD_CATEGORIES.items():
        if any(term in lowered for term in terms):
            categories.append(category)

    deduped: list[str] = []
    for category in categories:
        if category not in deduped:
            deduped.append(category)
    return deduped


_COMPLETION_KEYWORDS = (
    "fecha de finalizacion", "fecha de terminacion", "fecha limite de finalizacion",
    "terminacion de las obras", "finalizacion de las obras", "completion date",
    "date of completion", "date for completion", "practical completion",
    "substantial completion", "completion deadline", "contractual completion",
)
# A milestone, a partial/intermediate date or a start date is a different kind of date: a
# sentence mentioning one is never read as THE contractual completion deadline.
_NOT_COMPLETION_MARKERS = (
    "hito", "milestone", "parcial", "partial", "intermedi", "inicio", "comienzo",
    "commencement", "start",
)
# An ISO date is a standalone token: "2027-06-30T23:30:00" or "2027-06-30 23:30" carry a time (and
# possibly a zone) that this extractor does not interpret, so they are not calendar-exact dates.
_ISO_DATE_RE = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-]|t\d|\s+\d{1,2}:\d{2})")
_ISO_LIKE_RE = re.compile(r"(?<![\d-])\d{4}-\d{2}-\d{2}")
# Numeric day/month dates ("30/06/2027", "06/30/2027") depend on a locale this text does not state.
_NUMERIC_DATE_RE = re.compile(r"\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b")
_ES_MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11,
    "diciembre": 12,
}
_EN_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_ES_DATE_RE = re.compile(r"\b(\d{1,2}) de ([a-z]+) de (\d{4})\b")
_EN_DMY_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? ([a-z]+),? (\d{4})\b")
_EN_MDY_RE = re.compile(r"\b([a-z]+) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b")


def _completion_dates(sentence: str) -> tuple[set[str], bool]:
    """(calendar-exact dates a sentence states, whether it also holds a date-like token it
    cannot read exactly).

    Exact = an ISO date, or a day + month NAME + year (ES / EN). Not exact = an ISO date with a
    time, a numeric day/month date, or an impossible date: the sentence then states a date this
    extractor will not interpret, and the clause must not be read as if it stated none.
    """
    found: set[str] = set()

    def add(year: int, month: int, day: int) -> None:
        with contextlib.suppress(ValueError):
            found.add(date(year, month, day).isoformat())

    iso_valid = 0
    for y, m, d in _ISO_DATE_RE.findall(sentence):
        with contextlib.suppress(ValueError):
            found.add(date(int(y), int(m), int(d)).isoformat())
            iso_valid += 1
    for d, month, y in _ES_DATE_RE.findall(sentence):
        if month in _ES_MONTHS:
            add(int(y), _ES_MONTHS[month], int(d))
    for d, month, y in _EN_DMY_RE.findall(sentence):
        if month in _EN_MONTHS:
            add(int(y), _EN_MONTHS[month], int(d))
    for month, d, y in _EN_MDY_RE.findall(sentence):
        if month in _EN_MONTHS:
            add(int(y), _EN_MONTHS[month], int(d))
    unreadable = bool(_NUMERIC_DATE_RE.search(sentence)) or (
        len(_ISO_LIKE_RE.findall(sentence)) > iso_valid
    )
    return found, unreadable


def _extract_contract_completion_deadline(text: str) -> dict[str, Any] | None:
    """The contractual completion deadline, only when a clause states it once and exactly.

    Every sentence with a completion keyword (and no milestone / partial / start marker) is
    read. Exactly one calendar-exact date across them is the deadline. Two different dates, a
    sentence with several, or any date this extractor cannot read exactly make the statement
    AMBIGUOUS: it is returned as such (never resolved to the first date) so the comparison is
    reported NOT_ASSESSED. A duration ("plazo de 18 meses") states no date and yields None.
    """
    all_dates: set[str] = set()
    ambiguous = False
    stated = False
    for sentence in re.split(r"(?<=[.;])\s+|\n+", text):
        normalized = "".join(
            ch for ch in unicodedata.normalize("NFD", sentence.lower())
            if unicodedata.category(ch) != "Mn"
        )
        if not any(keyword in normalized for keyword in _COMPLETION_KEYWORDS):
            continue
        if any(marker in normalized for marker in _NOT_COMPLETION_MARKERS):
            continue
        dates, unreadable = _completion_dates(normalized)
        if not dates and not unreadable:
            continue
        stated = True
        all_dates |= dates
        ambiguous = ambiguous or unreadable or len(dates) > 1
    if not stated:
        return None
    if ambiguous or len(all_dates) != 1:
        return {
            "kind": "CONTRACT_COMPLETION_DEADLINE",
            "basis": "stated_in_clause_text",
            "ambiguous": True,
            "dates": sorted(all_dates),
        }
    return {
        "date": next(iter(all_dates)),
        "kind": "CONTRACT_COMPLETION_DEADLINE",
        "basis": "stated_in_clause_text",
    }


def _build_contract_clause_data(
    text: str, parsed_text: str, *, trust_local_contract_total_only: bool = False,
) -> dict[str, Any]:
    clause_type = _infer_contract_clause_type(text)
    affected_categories = _contract_affected_categories(clause_type, text)
    data: dict[str, Any] = {
        "category": affected_categories[0] if affected_categories else "LEGAL",
        "affected_categories": affected_categories,
        "source_document_type": "contract",
        "source": "contract_ingestion_deterministic",
    }

    # When a labelled total exists, only the original clause supplies it to
    # coherence. A USD reimbursement cannot inherit the EUR amount (or its locator).
    declared = _extract_contract_base_total(text)
    if not trust_local_contract_total_only and declared is None:
        declared = _extract_contract_base_total(parsed_text)
    amount = None
    currency_evidence: tuple[str, str] | None = None
    if declared is not None:
        amount, statement = declared
        currency_evidence = _contract_currency_evidence(statement, "")
    elif not trust_local_contract_total_only:
        # Keep the existing unlabeled EUR fallback, but bind its denomination
        # to the matched marker rather than to a different clause's currency.
        amount = _extract_numeric_money(text) or _extract_numeric_money(parsed_text)
        currency_evidence = ("EUR", "explicit") if amount is not None else None
    if amount is not None and currency_evidence is not None:
        data["currency"], data["currency_source"] = currency_evidence
        data["planned"] = amount
        data["total_amount"] = amount

    if clause_type == ClauseType.PENALTY:
        daily_rate, cap = penalty_rate_and_cap(text)
        if daily_rate is not None:
            data["daily_penalty_pct"] = daily_rate
        if cap is not None:
            data["penalty_cap_pct"] = cap
    if clause_type == ClauseType.PAYMENT:
        days = _extract_days(text)
        if days is not None:
            data["payment_term_days"] = days
    lowered = text.lower()
    # Unchanged on purpose (English keywords only): classifying Spanish delivery clauses as DELIVERY
    # must not start stamping every "plazo"/"hito" clause as at_risk and manufacture TIME findings.
    from src.analysis.domain.selective_review import enabled as selective_enabled

    if not selective_enabled() and any(
        term in lowered for term in ["schedule", "deadline", "milestone", "completion"]
    ):
        data["status"] = "at_risk"
    if clause_type == ClauseType.WARRANTY:
        months = _extract_months(text)
        if months is not None:
            data["warranty_months"] = months
    if clause_type == ClauseType.MILESTONE:
        deadline = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        if deadline:
            data["deadline"] = deadline.group(1)
    else:
        completion = _extract_contract_completion_deadline(text)
        if completion is not None:
            data["completion_deadline"] = completion
    if clause_type == ClauseType.QUALITY:  # noqa: SIM102
        if any(term in text.lower() for term in ["inspection", "testing", "acceptance"]):
            data["quality_standards"] = ["inspection-testing-acceptance"]
    if clause_type == ClauseType.SCOPE:
        data["deliverables"] = [{"name": text[:120]}]

    return data


# A numbered heading is only a source locator when its structure supplies
# evidence of a heading. A title-cased currency phrase ("5 Million Dollars")
# is not such evidence, even if it has two title-cased words. Ambiguous numeric
# prose remains AUTO-NNN and cannot be used for verified N4->N13 navigation.
#
# Explicit "5.2.-" and "SECTION 5.2" are handled independently by the
# hard-heading recognizer. For otherwise unmarked inline headings, accept
# only conventional contractual section titles; unknown titles fail closed.
_INLINE_CONTRACT_TITLES = re.compile(
    r"^(?:"
    r"General[ \t]+Conditions"
    r"|Payment[ \t]+(?:Terms|Conditions)"
    r"|Termination[ \t]+Rights"
    r"|Penalty[ \t]+Cap"
    r"|Scope[ \t]+of[ \t]+(?:Work|Works|Services)"
    r"|Definitions(?=[ \t]+(?-i:[a-z]))"
    r"|Notice(?=[ \t]+(?-i:[a-z]))"
    r"|Payment(?=[ \t]+(?-i:[a-z]))"
    r"|Penalty(?=[ \t]+(?-i:[a-z]))"
    r")(?![A-Za-zÁÉÍÓÚÜÑáéíóúüñ])",
    re.IGNORECASE,
)
# A standalone line can be a genuine one-word section heading ("1. Scope\n")
# even when the body begins on the next line. Still require an identifiable
# contractual title, not any capitalized currency/unit.
_STANDALONE_CONTRACT_TITLES = {
    "scope", "payment", "definitions", "notice", "notices", "liability",
    "warranty", "insurance", "price", "termination", "penalties",
    "delivery", "acceptance", "quality", "confidentiality", "duration",
}

def _bounded_numeric_heading(line: str) -> tuple[str, str] | None:
    """Parse at most seven 1-3 digit components without regex backtracking."""
    cursor = 0
    end_code = 0
    length = len(line)

    for component in range(7):
        start = cursor
        while cursor < length and line[cursor].isdecimal() and cursor - start < 3:
            cursor += 1
        if cursor == start or (cursor < length and line[cursor].isdecimal()):
            return None
        end_code = cursor
        if cursor + 1 < length and line[cursor] == "." and line[cursor + 1].isdecimal():
            if component == 6:
                return None
            cursor += 1
            continue
        break

    if cursor < length and line[cursor] == ".":
        cursor += 1
    if cursor >= length or line[cursor] not in " \t":
        return None
    while cursor < length and line[cursor] in " \t":
        cursor += 1
    if cursor == length:
        return None
    return line[:end_code], line[cursor:]


_PUNCTUATED_SECTION_TITLE = re.compile(
    r"^(?P<title>[A-ZÁÉÍÓÚÜÑ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ-]*)"
    r"[.:][ \t]+(?=[A-ZÁÉÍÓÚÜÑ])"
)
_NUMERIC_LINE_START = re.compile(r"(?m)^[ \t]*(?=\d)")
_CLAUSE_BOUNDARY = re.compile(
    r"(?m)^[ \t]*(?:"
    r"\d{1,3}(?:\.\d{1,3}){0,6}[ \t]*\.[ \t]*[-–]"
    r"|(?i:(?:CL[ÁA]USULA|ESTIPULACI[ÓO]N|ART[ÍI]CULO|CLAUSE|ARTICLE|SECTION|"
    r"ARTIGO|ANEXO|SE(?:C[ÇC]?|Ç)[AÃ]O))\w*"
    r"|(?i:(?:PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|S[ÉE]PTIMA|OCTAVA|NOVENA|D[ÉE]CIMA))\b"
    r")"
)


def _soft_source_heading_code(line: str) -> str | None:
    """Parse only recognizably structured unmarked numeric section headings.

    Unknown title-cased text is not source identity. The same predicate gates
    both span segmentation and persisted clause-code assignment.
    """
    candidate = _bounded_numeric_heading(line.strip())
    if candidate is None:
        return None
    code, title = candidate
    title = title.strip()
    if title.casefold().rstrip(".:") in _STANDALONE_CONTRACT_TITLES:
        return code
    punctuated = _PUNCTUATED_SECTION_TITLE.match(title)
    if punctuated and punctuated.group("title").casefold() in _STANDALONE_CONTRACT_TITLES:
        return code
    if _INLINE_CONTRACT_TITLES.match(title):
        return code
    return None

def _trimmed_clause_span(
    parsed_text: str,
    start_offset: int,
    end_offset: int,
) -> tuple[str, int, int] | None:
    raw = parsed_text[start_offset:end_offset]
    if not raw.strip():
        return None
    left_trim = len(raw) - len(raw.lstrip())
    right_trim = len(raw) - len(raw.rstrip())
    start = start_offset + left_trim
    end = end_offset - right_trim
    return parsed_text[start:end], start, end


def _merge_short_clause_spans(
    parsed_text: str,
    spans: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Keep every non-whitespace source character in a persisted clause row."""
    merged: list[tuple[int, int]] = []
    cursor = 0
    while cursor < len(spans):
        start, end = spans[cursor]
        trimmed = _trimmed_clause_span(parsed_text, start, end)
        if trimmed is not None and len(trimmed[0]) < 40 and cursor + 1 < len(spans):
            next_start, next_end = spans[cursor + 1]
            next_trimmed = _trimmed_clause_span(parsed_text, next_start, next_end)
            next_is_clause_boundary = next_trimmed is not None and (
                _CLAUSE_BOUNDARY.match(next_trimmed[0]) is not None
                or _soft_source_heading_code(next_trimmed[0].split("\n", 1)[0]) is not None
            )
            if next_is_clause_boundary:
                # A short preamble/heading must not hide the next clause's
                # source code. Preserve it as a row instead of merging across
                # an explicit contractual boundary.
                merged.append((start, end))
            else:
                spans[cursor + 1] = (start, next_end)
        else:
            merged.append((start, end))
        cursor += 1

    if len(merged) > 1:
        last = _trimmed_clause_span(parsed_text, *merged[-1])
        last_is_clause_boundary = last is not None and (
            _CLAUSE_BOUNDARY.match(last[0]) is not None
            or _soft_source_heading_code(last[0].split("\n", 1)[0]) is not None
        )
        if last is not None and len(last[0]) < 40 and not last_is_clause_boundary:
            previous_start, _ = merged[-2]
            merged[-2:] = [(previous_start, merged[-1][1])]
    return merged


def _long_clause_split_offset(text: str, start: int, end: int) -> int:
    """Prefer paragraph then sentence endings; always leave a bounded source row."""
    candidates: list[int] = []
    for pattern in (r"\n[ \t]*\n[ \t]*", r"(?<=[.!?])\s+"):
        candidates.extend(match.end() for match in re.finditer(pattern, text[start:end]))
    absolute = [start + candidate for candidate in candidates if start < start + candidate <= end]
    if absolute:
        return max(absolute)

    whitespace = [start + match.end() for match in re.finditer(r"\s+", text[start:end])]
    fitting_whitespace = [offset for offset in whitespace if start < offset <= end]
    return max(fitting_whitespace) if fitting_whitespace else end


def _split_clause_span_to_limit(
    parsed_text: str,
    start_offset: int,
    end_offset: int,
) -> list[tuple[str, int, int]]:
    """Split a source clause into at-most-4,000-character rows without truncation."""
    rows: list[tuple[str, int, int]] = []
    cursor = start_offset
    while end_offset - cursor > 4000:
        cut = _long_clause_split_offset(parsed_text, cursor, cursor + 4000)
        trimmed = _trimmed_clause_span(parsed_text, cursor, cut)
        if trimmed is not None:
            rows.append(trimmed)
        cursor = cut
    trimmed = _trimmed_clause_span(parsed_text, cursor, end_offset)
    if trimmed is not None:
        rows.append(trimmed)
    return rows


def _split_contract_clause_rows(
    parsed_text: str,
) -> list[tuple[str, int, int, str | None, int]]:
    """Build bounded source rows with their source code and continuation ordinal."""
    # Hard structural markers and soft recognizable titles share one source
    # identity predicate. Purely numeric prose must not split clause bodies.
    boundaries = {match.start() for match in _CLAUSE_BOUNDARY.finditer(parsed_text)}
    for candidate in _NUMERIC_LINE_START.finditer(parsed_text):
        line_end = parsed_text.find("\n", candidate.end())
        first_line = parsed_text[
            candidate.end():line_end if line_end != -1 else len(parsed_text)
        ]
        if _soft_source_heading_code(first_line) is not None:
            boundaries.add(candidate.start())
    ordered_boundaries = sorted(boundaries)
    spans: list[tuple[int, int]] = []

    if ordered_boundaries:
        cut_points = ([0] if ordered_boundaries[0] > 0 else []) + ordered_boundaries + [len(parsed_text)]
        spans = [
            (cut_points[index], cut_points[index + 1])
            for index in range(len(cut_points) - 1)
        ]
    else:
        cursor = 0
        for separator in re.finditer(r"\n\s*\n+", parsed_text):
            spans.append((cursor, separator.start()))
            cursor = separator.end()
        spans.append((cursor, len(parsed_text)))

    result: list[tuple[str, int, int, str | None, int]] = []
    for start, end in _merge_short_clause_spans(parsed_text, spans):
        trimmed = _trimmed_clause_span(parsed_text, start, end)
        if trimmed is not None:
            source_code = _explicit_source_clause_heading_code(trimmed[0])
            for continuation, row in enumerate(
                _split_clause_span_to_limit(parsed_text, trimmed[1], trimmed[2]),
                start=1,
            ):
                result.append((*row, source_code, continuation))
    return result


def _split_contract_clause_spans(
    parsed_text: str,
) -> list[tuple[str, int, int]]:
    """Compatibility view over bounded contract rows with exact source offsets."""
    return [(segment, start, end) for segment, start, end, _, _ in _split_contract_clause_rows(parsed_text)]


def _split_contract_into_clauses(parsed_text: str) -> list[str]:
    """Compatibility text-only view over the exact clause-span splitter."""
    return [segment for segment, _, _ in _split_contract_clause_spans(parsed_text)]


def _contract_clause_coverage_omissions(
    parsed_text: str,
    *,
    rows: list[tuple[str, int, int]] | None = None,
) -> list[dict[str, int | str]]:
    """Check actual persistible source spans; never assume a splitter is lossless.

    Only non-whitespace gaps and overlaps are material. Keep observations
    as offsets and stable codes: contract text must not enter metadata.
    """
    source_rows = _split_contract_clause_spans(parsed_text) if rows is None else rows
    omissions: list[dict[str, int | str]] = []
    valid_spans: list[tuple[int, int]] = []
    source_length = len(parsed_text)

    for segment, start, end in source_rows:
        if not (0 <= start < end <= source_length):
            omissions.append(
                {"kind": "contract_clause_invalid_span", "start_offset": start, "end_offset": end}
            )
            continue
        valid_spans.append((start, end))
        if parsed_text[start:end] != segment:
            omissions.append(
                {"kind": "contract_clause_text_mismatch", "start_offset": start, "end_offset": end}
            )
        if end - start > 4000:
            omissions.append(
                {"kind": "contract_clause_oversized_row", "start_offset": start, "end_offset": end}
            )

    def record_gap(start: int, end: int) -> None:
        gap = parsed_text[start:end]
        if not gap.strip():
            return
        first = start + len(gap) - len(gap.lstrip())
        last = start + len(gap.rstrip())
        omissions.append(
            {"kind": "contract_clause_uncovered_text", "start_offset": first, "end_offset": last}
        )

    cursor = 0
    for start, end in sorted(valid_spans):
        if start > cursor:
            record_gap(cursor, start)
        elif start < cursor:
            overlap_end = min(cursor, end)
            if parsed_text[start:overlap_end].strip():
                omissions.append(
                    {
                        "kind": "contract_clause_duplicate_text",
                        "start_offset": start,
                        "end_offset": overlap_end,
                    }
                )
        cursor = max(cursor, end)
    record_gap(cursor, source_length)
    return omissions


def _explicit_source_clause_heading_code(segment: str) -> str | None:
    """Only preserve an actual leading numbered clause heading.

    Do not mine internal mentions such as "under clause 5.2", derive IDs from
    model prose, or treat quantity-prefixed paragraphs as clause evidence.
    Header numbering remains a locator, not substantive claim support.
    """
    heading = segment.split("\n", 1)[0].strip()
    # 1.- or 5.2.- or 5.2. - source heading with a separator.
    separated = re.match(
        r"^(\d{1,3}(?:\.\d{1,3}){0,6})\s*\.\s*[-–](?=\s|$)",
        heading,
    )
    if separated:
        return separated.group(1)
    # A keyword-labeled source header ('Clause 5.2', 'Artigo 6.3').
    labelled = re.match(
        r"^(?:CLAUSE|SECTION|ARTICLE|CL[ÁA]USULA|ART[ÍI]CULO|ARTIGO|ANEXO|"
        r"SE(?:C[ÇC]?|Ç)[AÃ]O)[ \t]+"
        r"(\d{1,3}(?:\.\d{1,3}){0,6})(?=\b|\.)",
        heading,
        re.IGNORECASE,
    )
    if labelled:
        return labelled.group(1)

    # Avoid a second looser interpretation: a span recognized by the
    # splitter must be the same span eligible for an exact source code.
    return _soft_source_heading_code(heading)

def _extract_contract_clauses(
    *,
    document_id: UUID,
    project_id: UUID,
    tenant_id: TenantId,
    parsed_text: str,
    parsed_payload: dict[str, Any] | None = None,
    revision_id: UUID | None = None,
) -> list[Clause]:
    clauses: list[Clause] = []
    has_labelled_total = _extract_contract_base_total(parsed_text) is not None
    persistible_rows: list[tuple[str, int, int]] = []
    # Build offset index from text blocks if available
    text_blocks = parsed_payload.get("text_blocks", []) if isinstance(parsed_payload, dict) else []
    block_index = _build_text_block_index(text_blocks) if text_blocks else []
    for index, (segment, start_offset, end_offset, source_code, continuation) in enumerate(
        _split_contract_clause_rows(parsed_text),
        start=1,
    ):
        clause_type = _infer_contract_clause_type(segment)
        # Resolve overlapping blocks
        pages: list[int] = []
        bboxes: list[tuple[tuple[float, float, float, float], bool]] = []
        if block_index:
            for entry in block_index:
                # Overlap check
                if entry["end_offset"] <= start_offset or entry["start_offset"] >= end_offset:
                    continue
                page = entry.get("page")
                if isinstance(page, int):
                    pages.append(page)
                raw_bbox = entry.get("bbox")
                block_text = entry.get("text")
                block_start = entry.get("start_offset")
                block_end = entry.get("end_offset")
                exact_block_span = False
                if (
                    isinstance(block_text, str)
                    and isinstance(block_start, int)
                    and isinstance(block_end, int)
                ):
                    left_trim = len(block_text) - len(block_text.lstrip())
                    right_trim = len(block_text) - len(block_text.rstrip())
                    exact_block_span = (
                        start_offset == block_start + left_trim
                        and end_offset == block_end - right_trim
                    )

                if (
                    exact_block_span
                    and entry.get("ocr") is not True
                    and isinstance(raw_bbox, (list, tuple))
                    and len(raw_bbox) == 4
                    and all(isinstance(value, (int, float)) for value in raw_bbox)
                ):
                    x0, y0, x1, y1 = (float(value) for value in raw_bbox)
                    if x1 >= x0 and y1 >= y0:
                        # Parser-native PDF geometry describes the WHOLE text
                        # block. It is exact evidence geometry only when the
                        # clause span covers that complete source block. A
                        # partial overlap keeps its truthful page + offsets
                        # but MUST NOT inherit the block's full rectangle.
                        bboxes.append(
                            (
                                (x0, y0, x1 - x0, y1 - y0),
                                bool(entry.get("normalized", False)),
                            )
                        )
        # Determine truthful location semantics
        unique_pages = sorted(set(pages))
        page_number: int | None = None
        bbox: list[float] | None = None
        bbox_normalized = False
        if len(unique_pages) == 1:
            page_number = unique_pages[0]
            # A single source block has exact geometry. Multiple blocks keep
            # the real page but do not invent a merged rectangle.
            if len(bboxes) == 1:
                bbox = list(bboxes[0][0])
                bbox_normalized = bboxes[0][1]
            else:
                bbox = None
        # Build evidence_location
        evidence_location = {
            "revision_id": str(revision_id) if revision_id else None,
            "page_number": page_number,
            "page_numbers": unique_pages if unique_pages else [],
            "bbox": bbox,
            "normalized": bbox_normalized if bbox is not None else False,
        }
        extracted = _build_contract_clause_data(
            segment, parsed_text, trust_local_contract_total_only=has_labelled_total,
        )
        extracted["evidence_location"] = evidence_location
        clauses.append(
            Clause(
                id=uuid4(),
                project_id=project_id,
                tenant_id=tenant_id,
                document_id=document_id,
                # Numeric source headers survive ingestion for N4→N13 exact
                # persisted-code matching; prose/unlabeled spans keep AUTO.
                clause_code=(source_code or f"AUTO-{index:03d}")
                if continuation == 1
                else f"{source_code or f'AUTO-{index:03d}'}~{continuation}",
                clause_type=clause_type,
                title=segment[:80],
                full_text=segment,
                text_start_offset=start_offset,
                text_end_offset=end_offset,
                extracted_entities=extracted,
                extraction_confidence=0.65,
                extraction_model="deterministic-contract-ingestion",
            )
        )
        persistible_rows.append((segment, start_offset, end_offset))

    omissions = _contract_clause_coverage_omissions(parsed_text, rows=persistible_rows)
    if omissions:
        # A partial/duplicated source row is an ingestion error, not a
        # successful extraction with silently missing contractual evidence.
        raise ValueError(f"contract_clause_coverage_failed:{omissions[0]['kind']}")
    return clauses


def _dispatch_failed_task(**kwargs: Any) -> None:
    """Schedule deferred failure handling in Celery when available."""
    apply_async = getattr(handle_failed_task, "apply_async", None)
    if callable(apply_async):
        apply_async(kwargs=kwargs)
        return

    logger.warning(
        "handle_failed_task_apply_async_unavailable",
        extra={"task_type": kwargs.get("task_type")},
    )
    handle_failed_task(**kwargs)


async def _push_trigger_failure_to_dlq(
    *,
    tenant_id: TenantId,
    document_id: UUID,
    error: Exception,
) -> None:
    await DLQService().push(
        tenant_id=tenant_id,
        task_type="document_analysis",
        document_id=document_id,
        payload={"document_id": str(document_id)},
        error_message=str(error),
    )


async def get_document_rag_chunk_count(
    *,
    session: Any,
    tenant_id: TenantId,
    document_id: UUID,
    revision_id: UUID | None = None,
) -> int:
    """TS-UD-OPS-DOCFLOW-B-001: count committed tenant-scoped RAG chunks.

    Lane C / C3a: with a ``revision_id`` only that revision's (stamped) chunks
    count. Other revisions' chunks are retained (a trusted V1 index survives a
    pending V2), so they must never make a V2 whose embedding failed look ready.
    """
    query = """
        SELECT COUNT(*)
        FROM document_chunks
        WHERE tenant_id = CAST(:tenant_id AS uuid)
          AND document_id = CAST(:document_id AS uuid)
        """
    params = {"tenant_id": str(tenant_id), "document_id": str(document_id)}
    if revision_id is not None:
        # Unstamped (pre-C3a) chunks can only be this revision's when the document
        # has a single revision -- the same rule the RAG readers apply.
        query += """
          AND (
            metadata ->> 'revision_id' = :revision_id
            OR (
              metadata ->> 'revision_id' IS NULL
              AND (
                SELECT count(*) FROM document_revisions r
                WHERE r.document_id = document_chunks.document_id
                  AND r.tenant_id = document_chunks.tenant_id
              ) <= 1
            )
          )
        """
        params["revision_id"] = str(revision_id)
    statement = text(query)

    result = await session.execute(statement, params)
    return int(result.scalar_one())


async def _run_analysis_graph_best_effort(
    *,
    orchestrator: Any,
    document: Any,
    parsed_text: str,
    tenant_id: TenantId,
    document_id: UUID,
    source_revision: DocumentRevision | None = None,
    n4_only_pilot: bool = False,
) -> dict[str, Any]:
    """Run normal graph or the isolated N1-N2-N4 pilot.

    Best-effort by design: a graph failure must not block the document from being
    marked ANALYZED, since its structured extraction already succeeded during
    parsing. The broad catch is intentional — any orchestrator error degrades to
    "no enrichment", never a stuck document.

    Returns a dict with ``analysis_id`` (str | None) and
    ``human_approval_required`` (bool). A LangGraph HITL interrupt is NOT a
    failure: it must be reported distinctly from "graph raised" or "graph ran
    but produced nothing" so the caller never auto-retries a legitimate,
    durably-checkpointed pause (see ``_run_document_analysis``).
    """
    graph_orchestrator = orchestrator or AnalysisOrchestratorFactory.create()
    # #758: the checkpoint thread is scoped to the processing ATTEMPT that
    # owns this run, not shared across every attempt on the document.
    #
    # It remains deterministic -- derived from the authority, never
    # randomized -- so a redelivery that re-adopts the SAME grant recomputes
    # the same thread and resumes its own checkpoint, which is what keeps a
    # retry from re-triggering a fresh HITL interrupt. What changes is that a
    # DIFFERENT attempt (a takeover after a lease expiry, a recovery
    # hand-off, a reprocess) gets a different thread, so a stale worker's
    # LangGraph appends -- which no database fence can prevent, since the
    # saver writes outside our transactions -- land on a lineage nothing
    # current names. Duplicate reviews are prevented by route_for_review's
    # find_active_review guard, which is keyed on the document, not the
    # thread.
    #
    # Injected into initial_state too, since human_interrupt_node reads
    # thread_id from state, not from the run() kwarg alone.
    authority = processing_authority.current_authority()
    thread_id = checkpoint_lineage.analysis_thread_id(
        document_id=document_id,
        authority=authority,
    )
    # Lane C PR-C2: the revision this run analyses is the one the #711
    # authority pinned -- never "the latest upload". It binds the #714 artifact
    # to its revision and lets N12 consult the temporal-review seam.
    pinned_revision = getattr(authority, "revision_id", None) if authority is not None else None
    # Only a tenant-scoped repository object bound to the EXACT processing
    # revision can establish the parser's claim. Never use metadata's revision
    # string as authority, nor infer coverage from short extracted text.
    attestation = None
    if (
        pinned_revision is not None
        and source_revision is not None
        and str(source_revision.revision_id) == str(pinned_revision)
    ):
        attestation = build_n12_source_attestation(
            metadata=getattr(document, "document_metadata", None),
            parsed_text=parsed_text,
            revision=source_revision,
            tenant_id=tenant_id,
            project_id=document.project_id,
            document_id=document_id,
        )
    # N4's revision-anchored parser-text provenance is independent of N12's
    # verified-full-original-source assurance. An explicitly UNVERIFIED DOCX
    # parser can still supply provisional N4 candidates without false recall.
    n4_identity = None
    if (
        pinned_revision is not None and source_revision is not None
        and str(source_revision.revision_id) == str(pinned_revision)
    ):
        from src.documents.application.n4_source_identity import (
            build_n4_source_identity,
        )
        n4_identity = build_n4_source_identity(
            metadata=getattr(document, "document_metadata", None),
            parsed_text=parsed_text, revision=source_revision,
            tenant_id=tenant_id, project_id=document.project_id,
            document_id=document_id,
        )
        if n4_identity is not None:
            page_lineage = read_revision_page_spans(
                getattr(document, "document_metadata", None),
                parsed_text=parsed_text,
                revision=source_revision,
            )
            if page_lineage is not None:
                # This key already belongs to ProjectState. L3 owns its
                # schema; provenance is supplied without changing its files.
                n4_identity["physical_page_lineage"] = page_lineage
                # Contract for L3/L4b: already coalesced, fail-closed,
                # revision/digest-bound A9 PageSpan dictionaries. L3 owns
                # the graph consumer; never silently claim it is connected.
                a9_projection = read_a9_physical_page_map(
                    getattr(document, "document_metadata", None),
                    parsed_text=parsed_text,
                    revision=source_revision,
                )
                if a9_projection is not None:
                    n4_identity["a9_physical_page_map"] = a9_projection
    initial_state: dict[str, Any] = {
        "document_text": parsed_text,
        "n4_source_identity": n4_identity,
        "project_id": str(document.project_id),
        "document_id": str(document.id),
        "doc_type": getattr(document.document_type, "value", "") if document.document_type else "",
        "tenant_id": str(tenant_id),
        "thread_id": thread_id,
        "document_filename": getattr(document, "filename", None),
        "messages": [],
        "extracted_risks": [],
        "extracted_wbs": [],
        "confidence_score": 0.0,
        "critique_notes": "",
        "human_feedback": "",
        "retry_count": 0,
        "human_approval_required": False,
        "analysis_id": None,
        "document_revision_id": str(pinned_revision) if pinned_revision else None,
        "n12_source_attestation": attestation,
        "force_full_pipeline": True,
        "n4_only_pilot": (
            (getattr(document, "document_metadata", None) or {}).get("n4_only_pilot")
            if n4_only_pilot else None
        ),
    }
    # #758: take the existing review's lineage over the moment this attempt
    # becomes authoritative -- BEFORE the graph starts.
    #
    # Claiming it at the HITL gate is too late: from the instant this worker
    # holds the new fence until the graph reaches N13, the active ReviewItem
    # still names the superseded attempt. A human approving in that window
    # resumes the dead lineage, and a direct HITL resume runs outside the
    # processing authority, so the #711 fence cannot stop it -- for a
    # reprocess it would resume an already superseded revision.
    #
    # Deliberately OUTSIDE the try below, which degrades a graph failure to
    # "no enrichment": an unclaimable lineage must fail closed and stay
    # retryable, never proceed to present a review that resumes someone
    # else's checkpoint. The review is briefly unresumable until this
    # attempt's interrupt checkpoint exists, which is the intended state.
    if not n4_only_pilot:
        await claim_review_lineage_for_current_attempt(
            thread_id=thread_id,
            tenant_id=str(tenant_id),
            document_id=str(document_id),
        )

    logger.info(
        "document_analysis_task_started",
        extra={"document_id": str(document_id), "tenant_id": str(tenant_id)},
    )
    try:
        if n4_only_pilot:
            from src.analysis.application.n4_only_pilot import run_n4_only_pilot
            result = await run_n4_only_pilot(initial_state)
            return {
                "analysis_id": None, "human_approval_required": False,
                "n4_only_pilot_status": result["n4_only_pilot_status"],
                "n4_pilot_run_id": result["n4_incremental_run_id"],
            }
        result = await graph_orchestrator.run(initial_state, thread_id=thread_id)
    except Exception:
        logger.exception(
            "document_analysis_graph_failed_nonfatal",
            extra={"document_id": str(document_id), "tenant_id": str(tenant_id)},
        )
        return {
            "analysis_id": None, "human_approval_required": False,
            **({"terminal_unassessed": True,
                "n4_only_pilot_status": "PARTIAL_UNASSESSED"} if n4_only_pilot else {}),
        }
    # A provider failure terminated the graph before N12 and the HITL gate.
    # A pre-existing analysis_id must not make the document appear ANALYZED.
    if result.get("workflow_terminated") is True:
        logger.warning(
            "document_analysis_terminated_unassessed",
            extra={
                "document_id": str(document_id),
                "reason": str(result.get("termination_reason") or "unassessed")[:100],
            },
        )
        blocker = result.get("analysis_blocker_code")
        return {
            "analysis_id": None, "human_approval_required": False,
            "terminal_unassessed": True,
            "analysis_blocker_code": blocker if blocker in (
                "N4_BUDGET_NOT_CONFIGURED", "N4_BUDGET_EXCEEDED",
                "N4_PARTIAL_RESULTS", "N4_PRIOR_RUN_RECONCILIATION_REQUIRED",
                "DOCUMENT_AI_EGRESS_BLOCKED",
            ) else None,
            "n4_incremental_run_id": result.get("n4_incremental_run_id"),
            "n4_incremental_source_sha256": result.get("n4_incremental_source_sha256"),
        }
    analysis_id = result.get("analysis_id")
    human_approval_required = bool(result.get("human_approval_required", False))
    coverage = result.get("n4_coverage")
    return {
        "analysis_id": analysis_id if isinstance(analysis_id, str) else None,
        "human_approval_required": human_approval_required,
        **({
            "n4_incremental_run_id": result.get("n4_incremental_run_id"),
            "n4_incremental_source_sha256": coverage.get("source_sha256"),
            "n4_coverage": coverage,
        } if isinstance(coverage, dict) and result.get("n4_incremental_source_sha256") in (
            None, coverage.get("source_sha256"),
        ) else {}),
    }


# Retry policy for ``documents.analyze_document``, declared once so the task and
# the test that guards it cannot drift apart. ``AnalysisIncompleteRetryableError``
# is only useful because ``autoretry_for`` catches it; if that were ever removed,
# every transient failure would silently become a one-shot give-up.
ANALYSIS_MAX_RETRIES = 3

ANALYSIS_TASK_RETRY_OPTIONS: dict[str, Any] = {
    "autoretry_for": (Exception,),
    # An analysis that exhausted its time budget is NOT retried automatically:
    # each run can bill N4 again and holds a worker slot for the whole limit.
    "dont_autoretry_for": TIME_LIMIT_ERRORS,
    "retry_kwargs": {"max_retries": ANALYSIS_MAX_RETRIES},
    "retry_backoff": True,
    "retry_backoff_max": 60,
}


class AnalysisIncompleteRetryableError(RuntimeError):
    """Analysis did not complete, and retrying it is worthwhile.

    ``process_document_analysis_async`` declares ``autoretry_for=(Exception,)``
    with ``max_retries=3``, so raising is the ONLY way to obtain an automatic
    retry: a normal return -- however honest its payload -- is a completed task
    to Celery. Leaving a document in a re-enterable state is not a retry; this
    exception is what actually re-enqueues one.

    Raised only AFTER the degraded status has been committed, so the document is
    already durably honest even if every retry is exhausted.
    """


# Document types whose product value depends on the N1-N17 free-text graph.
# Grounded in DOC_TYPES ("contract", "technical_spec", "budget", "schedule") and
# in how parsing treats them: schedule/budget are completed by structured parsing
# (schedule rows -> RAG, never canonical WBS (#852); budget -> reparsable revision,
# never canonical BOM (#860)) and legitimately
# never need the text graph.
TEXT_ANALYSIS_DOCUMENT_TYPES: frozenset[DocumentType] = frozenset(
    {
        DocumentType.CONTRACT,
        DocumentType.TECHNICAL_SPEC,
        DocumentType.SPECIFICATION,
    }
)


def requires_text_analysis(
    document_type: DocumentType | None, parsed_text: str | None
) -> bool:
    """Whether this document's analysis is incomplete without the N1-N17 graph.

    Deliberately NOT ``bool(parsed_text)`` alone. ``composite_file_parser``
    emits ``text_blocks`` for ANY PDF or DOCX, so a schedule or budget uploaded
    as a PDF carries incidental parsed text. Keying on text alone would hold
    those documents pending forever for a graph they never needed -- trading the
    old false-success bug for a false-incomplete one.

    A structured document is complete via structured parsing; only a free-text
    document that actually has text can be owed a graph run.
    """
    if document_type not in TEXT_ANALYSIS_DOCUMENT_TYPES:
        return False
    return bool(parsed_text)


def decide_document_status(
    *,
    requires_text_analysis: bool,
    rag_chunk_count: int,  # noqa: ARG001 — retained for existing keyword-call API
    graph_analysis_id: str | None,
) -> DocumentStatus:
    """Decide whether a document may be called ANALYZED.

    ANALYZED has to mean the analysis this document actually needed completed.
    Previously it was set unconditionally, so a contract whose N1-N17 graph never
    ran was indistinguishable from one fully analysed -- the shape observed in
    production, where a contract reached ANALYZED with zero RAG chunks, zero
    analyses and zero snapshots.

    Structured documents (schedule/budget) carry no free text, so no graph is
    required and zero chunks is their correct terminal outcome. Only free-text
    documents that genuinely needed the graph can be held back.

    PARSED_PENDING_ANALYSIS is reused rather than adding a new enum value: it
    already means "ingestion complete, analysis not yet started", it already
    satisfies ``Document.is_parsed()``, and ``_run_document_analysis`` accepts
    parsed documents -- so the degraded state is retryable by construction
    instead of being a dead end.
    """
    if not requires_text_analysis:
        return DocumentStatus.ANALYZED
    if graph_analysis_id:
        return DocumentStatus.ANALYZED
    return DocumentStatus.PARSED_PENDING_ANALYSIS


def should_retry_analysis(
    *,
    status: DocumentStatus,
    rag_outcome: str | None,
) -> bool:
    """Whether an incomplete analysis is worth re-enqueueing automatically.

    A completed document never retries. Beyond that the distinction is whether
    anything could plausibly change on its own:

    - MISCONFIGURED: an operator must set configuration. Three backoff retries
      would burn a worker and change nothing, and the resulting task failure
      would misreport a config problem as a transient one. Return normally
      instead, leaving the document pending for an operator.
    - PROVIDER_UNAVAILABLE / unknown / graph failure: plausibly transient, so
      take the bounded automatic retry the task already declares.

    Either way the document has already been persisted as incomplete, so
    exhausting the retries never yields ANALYZED.
    """
    if status is DocumentStatus.ANALYZED:
        return False
    return rag_outcome not in {
        RagIngestionOutcome.MISCONFIGURED.value, RagIngestionOutcome.EGRESS_BLOCKED.value,
    }


async def _run_document_analysis(
    *,
    tenant_id: TenantId,
    document_id: UUID,
    orchestrator: Any = None,
    automatic_retry_available: bool = False,
    generation: int | None = None,
    authority: Mapping[str, Any] | None = None,
    n4_only_pilot: bool = False,
) -> dict[str, Any]:
    """Analyze a parsed document under its fenced processing grant.

    #711: runs only under the document's ANALYSIS authority. The authority is
    bound for the graph run, so every durable seam the graph reaches (HITL
    review routing, checkpoint attach, N17 persistence, graph events, node
    error evidence, the artifact completion hook) re-verifies it in its own
    transaction; the terminal status/metadata write is fenced the same way.
    A worker that lost authority returns ``authority_lost`` and writes
    nothing -- no status, no retry, no DLQ entry.
    """
    await init_db()

    async with get_raw_session() as session:
        repo = SqlAlchemyDocumentRepository(session=session)
        document = await repo.get_by_id(tenant_id, document_id)
        if not document:
            raise ValueError("document not found or access denied")
        if is_health_schedule_csv(document.document_type, getattr(document, "filename", None)):
            return {"status": "skipped", "reason": "health_schedule_source_only"}
        if is_analysis_excluded(document.document_type):
            # PC-2b.3: a WBS source never enters N1-N17 (no status, no retry, no DLQ write).
            return {"status": "not_analysable", "document_id": str(document_id),
                    "reason": WBS_ANALYSIS_EXCLUDED_DETAIL}
        # Redelivery after the durable terminal seam must not replay graph
        # side effects.
        if document.upload_status is DocumentStatus.ANALYZED:
            return {
                "status": "already_complete",
                "document_id": str(document_id),
                "document_status": DocumentStatus.ANALYZED.value,
            }
        if not document.is_parsed():
            raise ValueError("document must be parsed before analysis")

        grant, claim_outcome = await _claim_processing(
            session,
            tenant_id=tenant_id,
            document_id=document_id,
            stage=ProcessingStage.ANALYSIS,
            revision_id=None,
            generation=generation,
            authority=authority,
        )
        if grant is None:
            await session.rollback()
            logger.info(
                "document_analysis_not_owned",
                extra={"document_id": str(document_id), "outcome": claim_outcome},
            )
            return {"status": claim_outcome, "document_id": str(document_id)}
        await session.commit()
        _note_progress(tenant_id=tenant_id, grant=grant)

        heartbeat = _ProcessingHeartbeat(grant)
        try:
            with processing_authority.bound_authority(grant):
                outcome = await _analyze_owned(
                    session=session,
                    repo=repo,
                    document=document,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    orchestrator=orchestrator,
                    automatic_retry_available=automatic_retry_available,
                    grant=grant,
                    n4_only_pilot=n4_only_pilot,
                )
        except ProcessingAuthorityLost as lost:
            await session.rollback()
            await _record_authority_lost(grant=grant, error=lost)
            return _authority_lost_result(document_id=document_id, grant=grant, error=lost)
        except Exception as error:
            await session.rollback()
            if isinstance(error, SoftTimeLimitExceeded):
                recorded = await _record_analysis_time_limit(
                    session, repo, tenant_id=tenant_id, document_id=document_id, grant=grant
                )
                if not recorded:
                    await _release_analysis_after_failure(session, grant, error)
                raise ProcessingTimeLimitExceeded() from error
            await _release_analysis_after_failure(session, grant, error)
            raise
        finally:
            await _stop_processing_heartbeat(heartbeat)

    result, retry, retry_error = outcome
    # Raised outside the session block: the degraded status is already committed,
    # so the document stays honestly incomplete even when every retry is spent.
    if retry:
        raise AnalysisIncompleteRetryableError(retry_error)
    return result


async def _record_analysis_time_limit(
    session: Any,
    repo: SqlAlchemyDocumentRepository,
    *,
    tenant_id: TenantId,
    document_id: UUID,
    grant: ProcessingAuthority,
) -> bool:
    """Persist a user-visible, retryable analysis timeout under the fence.

    The document stays PARSED_PENDING_ANALYSIS; ``analysis_last_attempt_incomplete``
    is what makes the lifecycle FAILED_RETRYABLE (so the UI offers Retry), and
    the Spanish message is shown as its status detail. Returns True when the
    state was durably written; False means another owner holds the document
    (nothing written) or the write failed (caller falls back to releasing the
    lease so the reconciler can act).
    """
    try:
        document = await repo.get_by_id(tenant_id, document_id)
        metadata = dict((document.document_metadata or {}) if document else {})
        metadata["analysis_last_attempt_incomplete"] = True
        metadata["analysis_failure_code"] = PROCESSING_TIME_LIMIT_CODE
        metadata["analysis_failure_message"] = PROCESSING_TIME_LIMIT_MESSAGE_ES
        await processing_authority.verify_in_transaction(session, grant)
        await repo.update_metadata(tenant_id, document_id, metadata)
        await processing_authority.settle(
            session,
            grant,
            phase=ProcessingPhase.PENDING,
            outcome="analysis_time_limit",
            error=PROCESSING_TIME_LIMIT_MESSAGE_ES,
        )
        await session.commit()
    except ProcessingAuthorityLost:
        await session.rollback()
        return False
    except Exception:  # noqa: BLE001 - the timeout itself stays the primary outcome
        await session.rollback()
        logger.exception(
            "document_analysis_time_limit_record_failed",
            extra={"document_id": str(document_id)},
        )
        return False
    _note_progress(failure_recorded=True)
    return True


async def _record_analysis_time_limit_outside_task(
    tenant_id: TenantId, document_id: UUID, progress: _TaskProgress
) -> None:
    """The signal unwound the loop around the coroutine: record in a fresh loop."""
    grant = progress.grant
    if grant is None:
        return
    await init_db()
    async with get_raw_session() as session:
        repo = SqlAlchemyDocumentRepository(session=session)
        if await _record_analysis_time_limit(
            session, repo, tenant_id=tenant_id, document_id=document_id, grant=grant
        ):
            progress.failure_recorded = True
    try:
        await _push_trigger_failure_to_dlq(
            tenant_id=tenant_id, document_id=document_id, error=ProcessingTimeLimitExceeded()
        )
    except Exception:  # noqa: BLE001 - observable, never replaces the primary outcome
        logger.exception(
            "document_analysis_time_limit_dlq_failed", extra={"document_id": str(document_id)}
        )


def _finish_analysis_time_limit(
    *, tenant_id: TenantId, document_id: UUID, progress: _TaskProgress
) -> dict[str, Any]:
    logger.error(
        "document_analysis_time_limit_exceeded",
        extra={"document_id": str(document_id), "already_recorded": progress.failure_recorded},
    )
    if not progress.failure_recorded and progress.grant is not None:
        try:
            run_async_db_task(
                _record_analysis_time_limit_outside_task(tenant_id, document_id, progress)
            )
        except Exception:  # noqa: BLE001 - the stale-processing reconciler is the backstop
            logger.exception(
                "document_analysis_time_limit_record_failed",
                extra={"document_id": str(document_id)},
            )
    return {
        "status": "time_limit_exceeded",
        "stage": "analysis",
        "document_id": str(document_id),
        "message": PROCESSING_TIME_LIMIT_MESSAGE_ES,
        "recorded": progress.failure_recorded,
    }


async def _release_analysis_after_failure(
    session: Any, grant: ProcessingAuthority, error: Exception
) -> None:
    """Give the lease back (still owned) so Celery's retry can take a new fence."""
    try:
        await processing_authority.settle(
            session,
            grant,
            phase=ProcessingPhase.PENDING,
            outcome="analysis_failed",
            error=str(error),
        )
        await session.commit()
    except ProcessingAuthorityLost:
        await session.rollback()
    except Exception:  # noqa: BLE001 - the primary analysis error must surface.
        await session.rollback()
        logger.exception(
            "document_analysis_lease_release_failed",
            extra={"document_id": str(grant.document_id)},
        )


async def _verified_n4_pin_coverage(
    session: Any, *, grant: ProcessingAuthority, project_id: UUID,
    run_id: UUID, digest: str, reviewable: bool, coverage: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Read the exact current ledger before pinning any document metadata."""
    rows = (await session.execute(text("""
        SELECT r.status AS run_status, r.total_windows, w.ordinal, w.status,
               w.blocked_reason, w.findings_sha256, w.unresolved_refs,
               (w.committed_at IS NOT NULL AND w.findings_sha256 IS NOT NULL) AS has_result,
               (SELECT count(*) FROM public.n4_usage_reservations u
                 WHERE u.tenant_id=w.tenant_id AND u.run_id=w.run_id
                   AND u.window_ordinal=w.ordinal) AS attempts,
               EXISTS (SELECT 1 FROM public.n4_usage_reservations u
                 WHERE u.tenant_id=w.tenant_id AND u.run_id=w.run_id
                   AND u.window_ordinal=w.ordinal AND u.status IN ('RESERVED','UNKNOWN')) AS inflight
          FROM public.n4_extraction_runs r
          JOIN public.document_revisions dr
            ON dr.tenant_id=r.tenant_id AND dr.project_id=r.project_id
           AND dr.document_id=r.document_id AND dr.revision_id=r.document_revision_id
           AND dr.valid_to IS NULL
          JOIN public.n4_extraction_windows w ON w.tenant_id=r.tenant_id AND w.run_id=r.run_id
         WHERE r.tenant_id=CAST(:tenant AS uuid) AND r.project_id=CAST(:project AS uuid)
           AND r.document_id=CAST(:document AS uuid) AND r.document_revision_id=CAST(:revision AS uuid)
           AND r.run_id=CAST(:run AS uuid) AND r.source_sha256=:digest
           AND r.generation=:generation AND r.fencing_token=:fence
         ORDER BY w.ordinal
    """), {
        "tenant": str(grant.tenant_id), "project": str(project_id),
        "document": str(grant.document_id), "revision": str(grant.revision_id),
        "run": str(run_id), "digest": digest,
        "generation": grant.generation, "fence": grant.fencing_token,
    })).mappings().all()
    if not rows or [w["ordinal"] for w in rows] != list(range(rows[0]["total_windows"])):
        return None
    examined = sum(w["status"] == "EXAMINED" for w in rows)
    blocked = [w for w in rows if w["status"] == "BLOCKED"]
    gap_windows = [w["ordinal"] for w in blocked]
    if reviewable:
        expected_status = "COMPLETE_WITH_GAPS" if blocked else "COMPLETE"
        expected_ledger = "PARTIAL" if blocked else "COMPLETE"
        global_partial = False
        if coverage and coverage.get("global_partial_coverage") is True and len(rows) == len(blocked) == 1:
            from src.analysis.adapters.persistence.n4_incremental_store import (
                GLOBAL_COVERAGE_SNAPSHOT_KEY,
            )
            from src.analysis.application.n4_directed_coverage import (
                CLOSED_RECOVERY_STOPS,
                section_coverage,
            )

            window = rows[0]
            checkpoints = [
                ref[GLOBAL_COVERAGE_SNAPSHOT_KEY] for ref in (window["unresolved_refs"] or [])
                if isinstance(ref, dict) and GLOBAL_COVERAGE_SNAPSHOT_KEY in ref
            ]
            if len(checkpoints) == 1 and isinstance(checkpoints[0], dict):
                snap = checkpoints[0]
                global_partial = bool(
                    window["has_result"]
                    and window["blocked_reason"] in CLOSED_RECOVERY_STOPS
                    and snap.get("coverage_problem")
                    and snap.get("findings_sha256") == window["findings_sha256"]
                    and coverage.get("section_coverage") == section_coverage(
                        snap["examined"], snap["not_examined"],
                    )
                )
        if (
            coverage is None or rows[0]["run_status"] != expected_ledger
            or (not examined and not global_partial) or examined + len(blocked) != len(rows)
            or any(w["inflight"] for w in rows)
            or coverage.get("schema_version") != N4_COVERAGE_SCHEMA_VERSION
            or coverage.get("run_id") != str(run_id) or coverage.get("source_sha256") != digest
            or coverage.get("status") != expected_status
            or coverage.get("total_windows") != len(rows)
            or coverage.get("examined_windows") != examined
            or coverage.get("gap_windows") != gap_windows
        ):
            return None
        return coverage
    if rows[0]["run_status"] not in ("RUNNING", "PARTIAL") or not any(w["has_result"] for w in rows):
        return None
    known = {kind.value for kind in N4FailureKind}
    return {
        "schema_version": N4_COVERAGE_SCHEMA_VERSION,
        "status": "INCOMPLETE", "run_id": str(run_id), "source_sha256": digest,
        "total_windows": len(rows), "examined_windows": examined, "gap_windows": gap_windows,
        "gaps": [
            {
                "ordinal": w["ordinal"], "attempts": w["attempts"],
                "failure_kind": w["blocked_reason"] if w["blocked_reason"] in known else "UNCLASSIFIED",
                "reason": w["blocked_reason"] if w["blocked_reason"] in known else "Window requires review",
                "page_start": None, "page_end": None, "resolution": "OPEN",
            }
            for w in blocked
        ],
    }


async def _analyze_owned(
    *,
    session: Any,
    repo: SqlAlchemyDocumentRepository,
    document: Any,
    tenant_id: TenantId,
    document_id: UUID,
    orchestrator: Any,
    automatic_retry_available: bool,
    grant: ProcessingAuthority,
    n4_only_pilot: bool = False,
) -> tuple[dict[str, Any], bool, str]:
    parsed_text = (
        document.document_metadata.get("parsed_text") if document.document_metadata else None
    )
    chunk_count = await get_document_rag_chunk_count(
        session=session,
        tenant_id=tenant_id,
        document_id=document_id,
        revision_id=grant.revision_id,
    )

    # N4/N12 are full-source extraction and critique, NOT retrieval. Requiring
    # committed RAG/embeddings chunks before the document graph silently
    # prevents contractual risk analysis whenever embeddings are unavailable.
    # Structured source types stay outside the text graph; for free-text
    # sources N2's parsed text is the input, regardless of RAG chunk count.
    # The chunk count remains a separate Health/retrieval-coverage signal.
    human_approval_required = False
    graph_terminal_unassessed = False
    graph_blocker_code: str | None = None
    graph_n4_run_id: str | None = None
    graph_n4_source_sha256: str | None = None
    graph_n4_coverage: dict[str, Any] | None = None
    n4_pilot_status: str | None = None
    source_revision = None
    if n4_only_pilot and not requires_text_analysis(document.document_type, parsed_text):
        raise ValueError("N4-only pilot requires an extractable text contract")
    if isinstance(parsed_text, str) and requires_text_analysis(document.document_type, parsed_text):
        # Repository read is tenant-scoped and bound to this processing grant.
        # Missing revision or mismatched identity yields NO coverage assertion.
        # A repository error is not downgraded to an untrusted positive grant.
        source_revision = (
            await SqlAlchemyDocumentRevisionRepository(session).get_by_id(
                grant.revision_id, tenant_id
            )
            if grant.revision_id is not None
            else None
        )
        graph_result = await _run_analysis_graph_best_effort(
            orchestrator=orchestrator,
            document=document,
            parsed_text=parsed_text,
            tenant_id=tenant_id,
            document_id=document_id,
            source_revision=source_revision,
            n4_only_pilot=n4_only_pilot,
        )
        n4_pilot_status = graph_result.get("n4_only_pilot_status")
        analysis_id = graph_result["analysis_id"]
        human_approval_required = graph_result["human_approval_required"]
        graph_terminal_unassessed = bool(graph_result.get("terminal_unassessed"))
        graph_blocker_code = graph_result.get("analysis_blocker_code")
        graph_n4_run_id = graph_result.get("n4_incremental_run_id")
        graph_n4_source_sha256 = graph_result.get("n4_incremental_source_sha256")
        graph_n4_coverage = graph_result.get("n4_coverage")
    else:
        analysis_id = None
        logger.info(
            "document_analysis_graph_skipped",
            extra={
                "document_id": str(document_id),
                "tenant_id": str(tenant_id),
                "reason": "no_parsed_text" if not parsed_text else "structured_document_type",
            },
        )

    # Structured extraction completing is not the same claim as the analysis
    # completing. A free-text contract whose graph never ran stays in a
    # retryable state instead of advertising success it does not have.
    structured_unassessed = False
    # BC3 follows its existing distinct parser contract.
    if (
        document.document_type in {DocumentType.BUDGET, DocumentType.SCHEDULE}
        and (document.file_format or "").lower() in {".pdf", ".xlsx"}
    ):
        meta = document.document_metadata or {}
        units = (meta.get("source_units_by_revision") or {}).get(str(grant.revision_id))
        structured_unassessed = isinstance(units, dict) and units.get("state") != "SOURCE_OBSERVED"
        if structured_unassessed:
            graph_terminal_unassessed = True
    status = decide_document_status(
        requires_text_analysis=requires_text_analysis(
            document.document_type, parsed_text
        ),
        rag_chunk_count=chunk_count,
        graph_analysis_id=analysis_id,
    )
    if structured_unassessed:
        status = DocumentStatus.PARSED_PENDING_ANALYSIS
    await repo.update_status(tenant_id, document_id, status)
    completed = status is DocumentStatus.ANALYZED
    rag_outcome = (
        document.document_metadata.get("rag_ingestion_outcome")
        if document.document_metadata
        else None
    )
    # A LangGraph HITL interrupt is a legitimate, durably-checkpointed
    # pause -- not a failure, and not "incomplete" in the retryable
    # sense. Auto-retrying it would re-run the whole graph, orphan the
    # pending review, and (pre-fix) mint a duplicate one.
    retry = (
        not n4_only_pilot
        and should_retry_analysis(status=status, rag_outcome=rag_outcome)
        and not human_approval_required
        and not graph_terminal_unassessed
    )

    # #712 truthfulness contract:
    # - while Celery still has an automatic retry available, the durable
    #   user-facing state remains ANALYSIS_PENDING;
    # - FAILED_RETRYABLE is persisted only after the automatic budget is
    #   exhausted, or immediately for a non-retryable incomplete outcome
    #   such as MISCONFIGURED;
    # - HITL pauses are represented by durable review_items instead.
    n4_pilot_complete = n4_pilot_status in (
        "PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED"
    )
    terminal_incomplete = (
        not completed and not n4_pilot_complete
        and not human_approval_required
        and (not retry or not automatic_retry_available)
    )
    current_metadata = dict(document.document_metadata or {})
    metadata_changed = False
    if n4_only_pilot:
        marker = current_metadata.get("n4_only_pilot")
        if not isinstance(marker, dict) or not n4_pilot_status:
            raise ValueError("N4-only source/status marker disappeared")
        current_metadata["n4_only_pilot"] = {
            **marker, "state": n4_pilot_status,
            "n12_state": "UNASSESSED", "pdf_original_coverage": "UNVERIFIED",
        }
        metadata_changed = True
    # A finished attempt supersedes any earlier timeout note.
    for stale_key in ("analysis_failure_code", "analysis_failure_message"):
        if stale_key in current_metadata:
            current_metadata.pop(stale_key)
            metadata_changed = True
    if current_metadata.get("analysis_last_attempt_incomplete") != terminal_incomplete:
        if terminal_incomplete:
            current_metadata["analysis_last_attempt_incomplete"] = True
        else:
            current_metadata.pop("analysis_last_attempt_incomplete", None)
            current_metadata.pop("processing_failure", None)
        metadata_changed = True
    # Persist only a vetted code (never a provider exception, contract text,
    # or sensitive tenant financial details) so polling can distinguish
    # budget setup from a genuinely retryable processing failure.
    valid_blocker = graph_blocker_code if (
        terminal_incomplete and graph_blocker_code in (
            "N4_BUDGET_NOT_CONFIGURED", "N4_BUDGET_EXCEEDED",
            "N4_PARTIAL_RESULTS", "N4_PRIOR_RUN_RECONCILIATION_REQUIRED",
            "DOCUMENT_AI_EGRESS_BLOCKED",
        )
    ) else None
    # A reviewable coverage pin is a single revision/run/source identity.
    # A failed attempt can expose its partial candidates only if no prior pin exists.
    reviewable_pin = (
        not graph_terminal_unassessed and (completed or human_approval_required)
        and isinstance(graph_n4_coverage, dict)
        and graph_n4_coverage.get("status") in ("COMPLETE", "COMPLETE_WITH_GAPS")
        and graph_n4_coverage.get("run_id") == graph_n4_run_id
        and graph_n4_coverage.get("source_sha256") == graph_n4_source_sha256
    )
    first_partial_pin = (
        valid_blocker == "N4_PARTIAL_RESULTS"
        and not current_metadata.get("analysis_n4_run_id")
    )
    if (
        (reviewable_pin or first_partial_pin)
        and grant.revision_id is not None
        and graph_n4_run_id
        and isinstance(graph_n4_source_sha256, str)
        and re.fullmatch(r"[0-9a-f]{64}", graph_n4_source_sha256)
    ):
        pinned_run: UUID | None
        try:
            pinned_run = UUID(str(graph_n4_run_id))
        except (ValueError, TypeError):
            pinned_run = None
        if pinned_run is not None:
            verified_coverage = await _verified_n4_pin_coverage(
                session, grant=grant, project_id=document.project_id, run_id=pinned_run,
                digest=graph_n4_source_sha256, reviewable=reviewable_pin,
                coverage=graph_n4_coverage,
            )
            if verified_coverage is not None:
                pins: dict[str, Any] = {
                    "analysis_n4_run_id": str(pinned_run),
                    "analysis_n4_revision_id": str(grant.revision_id),
                    "analysis_n4_source_sha256": graph_n4_source_sha256,
                    "analysis_n4_coverage": verified_coverage,
                }
                if any(current_metadata.get(key) != value for key, value in pins.items()):
                    current_metadata.update(pins)
                    metadata_changed = True
    if current_metadata.get("analysis_blocker_code") != valid_blocker:
        if valid_blocker:
            current_metadata["analysis_blocker_code"] = valid_blocker
        else:
            current_metadata.pop("analysis_blocker_code", None)
        metadata_changed = True
    if metadata_changed:
        await repo.update_metadata(tenant_id, document_id, current_metadata)
    result_status = (
        "structured_unassessed" if structured_unassessed else
        "n4_pilot_proposed" if n4_pilot_complete else
        "n4_pilot_partial" if n4_only_pilot else
        "waiting_for_review" if human_approval_required else
        "completed" if completed else "incomplete"
    )
    # #711: the terminal write commits only for the exact current owner. Only
    # a completed analysis closes the stage; an incomplete / paused one stays
    # unowned-PENDING so a retry, the recovery sweep or a HITL resume can act.
    await processing_authority.settle(
        session,
        grant,
        phase=(
            ProcessingPhase.COMPLETED if completed or n4_pilot_complete
            else ProcessingPhase.FAILED if n4_only_pilot or structured_unassessed else ProcessingPhase.PENDING
        ),
        outcome=result_status,
    )
    if parsed_text and document.document_type == DocumentType.CONTRACT and (
        completed or n4_pilot_complete or human_approval_required
    ):
        from src.alerts.adapters.persistence.contract_deadlines import (
            current_date,
            persist_revision_deadlines,
        )

        await session.execute(
            text("SELECT set_config('app.current_tenant', :tenant, true)"),
            {"tenant": str(tenant_id)},
        )
        await persist_revision_deadlines(
            session, document=document, revision=source_revision, parsed_text=parsed_text,
            tenant_id=tenant_id, project_id=document.project_id, document_id=document_id,
            as_of=current_date(),
        )
    await session.commit()
    logger.info(
        "document_analysis_task_finished",
        extra={
            "document_id": str(document_id),
            "tenant_id": str(tenant_id),
            "analysis_id": analysis_id,
            "persisted": bool(analysis_id),
            "document_status": status.value,
            "rag_chunk_count": chunk_count,
            "automatic_retry_available": automatic_retry_available,
            "terminal_incomplete": terminal_incomplete,
        },
    )
    if human_approval_required:
        logger.info(
            "document_analysis_waiting_for_review",
            extra={
                "document_id": str(document_id),
                "tenant_id": str(tenant_id),
                "will_retry": False,
            },
        )
    elif not completed:
        logger.warning(
            "document_analysis_incomplete",
            extra={
                "document_id": str(document_id),
                "tenant_id": str(tenant_id),
                "reason": "graph_did_not_persist",
                "rag_outcome": rag_outcome,
                "will_retry": retry,
            },
        )

    result = {
        "status": result_status,
        "document_id": str(document_id),
        "analysis_id": analysis_id,
        "persisted": bool(analysis_id),
        "document_status": status.value,
        "human_approval_required": human_approval_required,
        "will_retry": retry,
        **({"n4_only_pilot_status": n4_pilot_status,
            "n12_status": "UNASSESSED"} if n4_only_pilot else {}),
    }
    retry_error = (
        f"document {document_id} analysis incomplete "
        f"(rag_outcome={rag_outcome or 'unknown'}, chunks={chunk_count})"
    )
    return result, retry, retry_error


class _SavepointedUseCase:
    """Run every async call of a use case inside its own SAVEPOINT.

    #711: ingestion stages all of its outputs in ONE transaction that commits
    only after the processing authority is re-verified. A single failing
    extraction row (e.g. a duplicate stakeholder email) must roll back only
    itself, never poison that transaction.
    """

    def __init__(self, session: Any, use_case: Any) -> None:
        self._session = session
        self._use_case = use_case

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._use_case, name)
        if not inspect.iscoroutinefunction(attribute):
            return attribute

        async def _in_savepoint(*args: Any, **kwargs: Any) -> Any:
            async with self._session.begin_nested():
                return await attribute(*args, **kwargs)

        return _in_savepoint


class _StagedStakeholderRepository(SqlAlchemyStakeholderRepository):
    """#711: stakeholders join the fenced ingestion transaction.

    The public use case commits after every insert; inside ingestion that
    commit would publish a stakeholder before the worker's authority is
    verified. Staging (flush) keeps it in the fenced transaction.
    """

    async def commit(self) -> None:
        await self.session.flush()


async def _claim_processing(
    session: Any,
    *,
    tenant_id: UUID,
    document_id: UUID,
    stage: ProcessingStage,
    revision_id: UUID | None,
    generation: int | None,
    authority: Mapping[str, Any] | None,
) -> tuple[ProcessingAuthority | None, str]:
    """Obtain this invocation's processing authority, or say why not.

    A recovery message carries the exact authority the sweep claimed; it is
    adopted once (CLAIMED -> RUNNING) and never replaced by a fresh fence just
    because the message was (re)delivered. Any other invocation acquires, and
    acquire never steals from a valid owner.
    """
    if authority is not None:
        passed = ProcessingAuthority.from_message(authority)
        if (
            passed is None
            or passed.document_id != document_id
            or passed.tenant_id != tenant_id
            or passed.stage is not stage
        ):
            return None, "authority_invalid"
        if await processing_authority.adopt(session, passed):
            return passed, "adopted"
        return None, "authority_lost"
    acquired = await processing_authority.acquire(
        session,
        tenant_id=tenant_id,
        document_id=document_id,
        stage=stage,
        revision_id=revision_id,
        generation=generation,
    )
    return acquired.authority, acquired.outcome.value


async def _record_authority_lost(
    *,
    grant: ProcessingAuthority,
    error: ProcessingAuthorityLost,
    original_error: BaseException | None = None,
) -> None:
    """Best-effort, fenced, visible record of a lost authority (own session).

    ``original_error`` is the failure that coincided with the lost authority.
    It is stored with the authority-lost record under the same fence; when the
    fence refuses the write (a newer owner exists) it is logged with the
    generation and fencing token instead, so the cause is never silently lost.
    Never raises: the worker's outcome stays ``authority_lost`` whatever happens.
    """
    cause = (
        (type(original_error).__name__, str(original_error)) if original_error is not None else None
    )
    recorded = False
    try:
        async with get_raw_session() as session:
            recorded = await processing_authority.record_authority_lost(
                session,
                grant,
                error_class=type(error).__name__,
                message=str(error),
                original_error=cause,
            )
            if recorded:
                await session.commit()
            else:
                await session.rollback()
    except Exception:
        logger.exception(
            "document_processing_authority_lost_record_failed",
            extra={"document_id": str(grant.document_id)},
        )
    if cause is not None and not recorded:
        logger.warning(
            "document_processing_original_error_fenced_out",
            extra={
                "document_id": str(grant.document_id),
                "stage": grant.stage.value,
                "generation": grant.generation,
                "fencing_token": grant.fencing_token,
                "original_error_class": cause[0],
                "original_error": cause[1][:500],
            },
        )


def _authority_lost_result(
    *, document_id: UUID, grant: ProcessingAuthority, error: ProcessingAuthorityLost
) -> dict[str, Any]:
    logger.warning(
        "document_processing_authority_lost_before_write",
        extra={
            "document_id": str(document_id),
            "stage": grant.stage.value,
            "fencing_token": grant.fencing_token,
            "reason": str(error),
        },
    )
    return {
        "status": "authority_lost",
        "document_id": str(document_id),
        "stage": grant.stage.value,
        "fencing_token": grant.fencing_token,
    }


async def _process(
    document_id: UUID,
    revision_id: UUID | None = None,
    *,
    generation: int | None = None,
    authority: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch, parse, update, and trigger analysis for a document.

    P0b: the bytes come from the pinned revision's immutable object (or the current
    revision for messages without ``revision_id``), never from a mutable document path.

    #711: the worker first obtains the document's processing authority
    (attempt + owner token + fencing token under a DB-clock lease). Every
    ingestion output -- stakeholders, RAG chunks, clauses, revision
    events, metadata and the status hand-over -- is staged in ONE transaction
    that commits only after the authority is re-verified in that same
    transaction. A worker that lost authority (lease expired and taken over,
    or superseded by a new revision / reprocess) commits nothing, and never
    marks the document ERROR on the new owner's behalf.
    """
    await init_db()

    async with get_raw_session() as session:
        repo = SqlAlchemyDocumentRepository(session=session)

        document = await repo.get_by_id_internal(document_id)
        if not document:
            logger.error("Document with ID '%s' not found. Cannot process.", document_id)
            return {"status": "error", "message": "Document not found"}
        if is_health_schedule_csv(document.document_type, getattr(document, "filename", None)):
            return {"status": "skipped", "reason": "health_schedule_source_only"}
        if is_analysis_excluded(document.document_type):
            # PC-2b.3: a WBS source is never parsed here, chunked, extracted or analysed (no write).
            logger.warning("document_not_ingestible: document_id=%s", document_id)
            return {"status": "not_ingestible", "document_id": str(document_id),
                    "reason": WBS_ANALYSIS_EXCLUDED_DETAIL}

        def stakeholder_factory() -> Any:
            stk_repo = _StagedStakeholderRepository(session=session)
            return _SavepointedUseCase(
                session,
                CreateStakeholderUseCase(repository=stk_repo, document_repository=repo),
            )

        if document.created_by is None:
            raise ValueError("document has no created_by user_id")
        entity_extraction = DocumentsEntityExtractionService(
            stakeholder_use_case_factory=stakeholder_factory,
            # #852 / #860: no WBS or BOM writer -- a schedule / budget is observed,
            # never written as canonical WBS / BOM.
            user_id=document.created_by,
        )
        rag_ingestion = SqlAlchemyRagIngestionService(db_session=session, commit=False)

        raw_tenant_id = await repo.get_project_tenant_id(document.project_id)
        if not raw_tenant_id:
            logger.error("tenant_id_not_found_for_project: project_id=%s", document.project_id)
            return {"status": "error", "message": "Project not found"}
        tenant_id = require_tenant_id(raw_tenant_id)

        # G4: a redelivered ORIGINAL Celery message (no claimed authority)
        # must not silently take over an expired N4-only RUNNING attempt.
        # Once an INGESTION attempt has been adopted, only an explicit
        # owner-authorized manual claim with an exact fenced authority may
        # recover it. A stale task with authority is rejected by adopt().
        from src.documents.application.n4_only_ingestion_effects_guard import (
            manual_claim_required,
        )

        if manual_claim_required(document, authority):
            return {
                "status": "n4_only_manual_recovery_required",
                "document_id": str(document_id),
            }

        # ACK-loss redelivery after either durable seam is a no-op.
        if document.upload_status is DocumentStatus.ANALYZED:
            return {
                "status": "already_complete",
                "document_id": str(document_id),
                "document_status": DocumentStatus.ANALYZED.value,
            }
        if document.upload_status is DocumentStatus.PARSED_PENDING_ANALYSIS:
            return {
                "status": "already_ingested",
                "document_id": str(document_id),
                "document_status": DocumentStatus.PARSED_PENDING_ANALYSIS.value,
            }

        # Resolve the pinned revision read-only BEFORE any write: a task pinned
        # to an older revision that arrives after a newer one became current
        # may remain historical evidence but must never move the mutable
        # document state backwards (not even to PARSING).
        revision_repository = SqlAlchemyDocumentRevisionRepository(session)
        source_revision: DocumentRevision | None = None
        resolution_error: Exception | None = None
        try:
            source_revision = await resolve_source_revision(
                revision_repository=revision_repository,
                document_id=document_id,
                tenant_id=tenant_id,
                revision_id=revision_id,
            )
            if revision_id is not None and source_revision is not None:
                current_revision = await revision_repository.get_current(
                    document_id, tenant_id
                )
                if (
                    current_revision is not None
                    and current_revision.revision_id != source_revision.revision_id
                ):
                    return {
                        "status": "superseded",
                        "document_id": str(document_id),
                        "revision_id": str(source_revision.revision_id),
                        "current_revision_id": str(current_revision.revision_id),
                    }
        except Exception as error:  # noqa: BLE001 - recorded by the fenced failure path below
            resolution_error = error

        # #711: take processing authority, atomically with the PARSING status.
        # The document row is locked before the authority row, the same order
        # every other writer (reprocess, recovery) uses.
        await repo.update_status(tenant_id, document_id, DocumentStatus.PARSING)
        grant, claim_outcome = await _claim_processing(
            session,
            tenant_id=tenant_id,
            document_id=document_id,
            stage=ProcessingStage.INGESTION,
            # Lane C / C3a: a legacy message without revision_id still ingests one
            # concrete revision (the current one, resolved above); the authority is
            # acquired FOR it, so the analysis that follows is pinned to it. A
            # conflicting binding is refused by acquire (fail closed).
            revision_id=(
                revision_id
                if revision_id is not None or source_revision is None
                else source_revision.revision_id
            ),
            generation=generation,
            authority=authority,
        )
        if grant is None:
            await session.rollback()
            logger.info(
                "document_ingestion_not_owned",
                extra={"document_id": str(document_id), "outcome": claim_outcome},
            )
            return {"status": claim_outcome, "document_id": str(document_id)}
        # G4: the worker must prove that no side-effecting ingestion step
        # started. The BEFORE_EFFECTS marker lands in the exact transaction
        # that made this worker RUNNING; a crash after ADOPT but before entry
        # into _ingest_owned therefore leaves a recoverable durable proof.
        n4_only_marker_present = isinstance(
            (document.document_metadata or {}).get("n4_only_pilot"), dict
        )
        if n4_only_marker_present:
            from src.documents.application.n4_only_ingestion_effects_guard import (
                record_before_ingestion_effects,
            )

            await record_before_ingestion_effects(
                repo=repo, document=document, grant=grant
            )
        await session.commit()
        _note_progress(tenant_id=tenant_id, grant=grant, source_revision=source_revision)

        heartbeat = _ProcessingHeartbeat(grant)
        try:
            if resolution_error is not None:
                raise resolution_error
            with processing_authority.bound_authority(grant):
                if n4_only_marker_present:
                    from src.documents.application.n4_only_ingestion_effects_guard import (
                        record_ingestion_effects_possible,
                    )

                    # This fenced commit is BEFORE R2 download, parser,
                    # stakeholder staging, RAG embeddings, N1/N2 or N4.
                    # If it fails, no ingestion side effects may begin.
                    await record_ingestion_effects_possible(
                        repo=repo, document=document, grant=grant
                    )
                return await _ingest_owned(
                    session=session,
                    repo=repo,
                    document=document,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    source_revision=source_revision,
                    grant=grant,
                    entity_extraction=entity_extraction,
                    rag_ingestion=rag_ingestion,
                )
        except ProcessingAuthorityLost as lost:
            await session.rollback()
            await _record_authority_lost(grant=grant, error=lost)
            return _authority_lost_result(document_id=document_id, grant=grant, error=lost)
        except Exception as error:
            logger.error("Error processing document %s: %s", document_id, error, exc_info=True)
            await session.rollback()
            raised: Exception = error
            if isinstance(error, SoftTimeLimitExceeded):
                # User-visible, retryable, and never auto-retried (see time_limits).
                raised = ProcessingTimeLimitExceeded()
                raised.__cause__ = error
            try:
                await _record_ingestion_failure(
                    session=session,
                    repo=repo,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    grant=grant,
                    source_revision=source_revision,
                    error=raised,
                )
                _note_progress(failure_recorded=True)
            except ProcessingAuthorityLost as lost:
                # The failure belongs to an attempt that no longer owns the
                # document: never mark the new owner's document ERROR.
                await session.rollback()
                await _record_authority_lost(grant=grant, error=lost, original_error=raised)
                return _authority_lost_result(document_id=document_id, grant=grant, error=lost)
            if raised is error:
                raise
            raise raised from error
        finally:
            await _stop_processing_heartbeat(heartbeat)


async def _ingest_owned(
    *,
    session: Any,
    repo: SqlAlchemyDocumentRepository,
    document: Any,
    tenant_id: TenantId,
    document_id: UUID,
    source_revision: DocumentRevision | None,
    grant: ProcessingAuthority,
    entity_extraction: DocumentsEntityExtractionService,
    rag_ingestion: SqlAlchemyRagIngestionService,
) -> dict[str, Any]:
    """The owned part of ingestion: compute, stage, then commit once, fenced."""
    storage = build_storage_service()
    file_path = await fetch_source_file(
        storage=storage, document=document, revision=source_revision
    )

    parsed_payload, corpus_snapshot = await parse_rag_source(
        parser=file_parser, document=document, file_path=file_path, revision=source_revision,
    )
    logger.info("Document parsing successful for document %s.", document_id)

    extraction_summary = await entity_extraction.extract_entities_from_document(
        document=document,
        parsed_payload=parsed_payload,
        tenant_id=tenant_id,
    )

    rag_result = await rag_ingestion.ingest_document_chunks(
        document=document,
        parsed_payload=parsed_payload,
        tenant_id=tenant_id,
        # C3a: chunks are stamped with the pinned revision; readers only serve the
        # trusted-current revision's chunks.
        revision_id=source_revision.revision_id if source_revision else None,
        **rag_source_proof(source_revision, corpus_snapshot),
    )

    document.document_metadata = document.document_metadata or {}
    text_blocks = parsed_payload.get("text_blocks", [])
    parsed_text = "\n\n".join(
        block.get("text", "") for block in text_blocks if isinstance(block.get("text"), str)
    ).strip()
    contract_clause_count = 0
    technical_requirement_count = 0
    metadata = dict(document.document_metadata or {})
    # #712: a fresh parse pass supersedes whatever the last analysis
    # attempt recorded -- a stale "failed, retry me" flag must not
    # survive a genuine re-upload/reprocess.
    metadata.pop("analysis_last_attempt_incomplete", None)
    metadata.pop("analysis_blocker_code", None)
    # A successful fresh parse supersedes a recorded lost-authority failure.
    metadata.pop("processing_failure", None)
    # Enum value only -- provider messages can carry credentials and
    # never belong in document metadata. Recorded so an operator (or a
    # retry) can tell "nothing to embed" from "provider misconfigured".
    metadata["rag_ingestion_outcome"] = rag_result.outcome.value
    record_revision_document_coverage(
        metadata,
        parsed_payload=parsed_payload,
        revision_id=source_revision.revision_id if source_revision else None,
        blob_hash=source_revision.blob_hash if source_revision else None,
    )
    if document.document_type in {DocumentType.BUDGET, DocumentType.SCHEDULE}:
        # P0: preserve native XLSX source rows per immutable revision, BEFORE
        # connecting to N8. Neither WBS nor procurement BOM can stand in for
        # original schedule activities or budget line items. Strict evidence
        # parsing rejects unevaluated formulas, but ordinary ingestion remains
        # permitted with an explicit UNASSESSED source-unit status.
        if document.document_type == DocumentType.SCHEDULE:
            await session.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
        unit_summary = await stage_structured_source_units(
            session=session,
            parser=file_parser.excel_parser,
            file_path=file_path,
            family=document.document_type.value,
            tenant_id=tenant_id,
            project_id=document.project_id,
            document_id=document_id,
            revision_id=source_revision.revision_id if source_revision else None,
            blob_hash=source_revision.blob_hash if source_revision else None,
            source_format=document.file_format,
            parser_coverage=parsed_payload.get("document_coverage"),
        )
        if source_revision is not None:
            summaries = dict(metadata.get("source_units_by_revision") or {})
            summaries[str(source_revision.revision_id)] = unit_summary
            metadata["source_units_by_revision"] = summaries
            metadata["structured_extraction"] = {
                "revision_id": str(source_revision.revision_id),
                "state": unit_summary.get("state"),
                "reason": unit_summary.get("reason"),
                "units": unit_summary.get("units", 0),
                "parser_coverage": unit_summary.get("parser_coverage"),
                "source_scope": unit_summary.get("source_scope"),
                "text_extracted": bool(parsed_text),
            }
        else:
            metadata["source_units_unassessed"] = unit_summary
    if document.document_type == DocumentType.BUDGET:
        if source_revision is not None and Path(source_revision.blob_key).suffix.lower() == ".bc3":
            reason = await stage_parsed_bc3_budget(session, source_revision, parsed_payload.get("budget"))
            if reason is not None:
                logger.info(
                    "budget_forecast_bc3_unavailable document_id=%s reason=%s", document_id, reason
                )
        # The declared budget total (and its denominations) is what coherence
        # reconciles against the contract total (DET-CRS-CONBUD / NEGMARGIN). It is
        # recorded for THIS pinned revision only: a proposed (or later rejected)
        # re-upload must not replace what the accepted revision declared, and readers
        # take the trusted-current revision's entry. A revision that declares none
        # records that, so approving it never revives an older revision's figure.
        stated_total = _extract_budget_stated_total(parsed_payload)
        record_revision_stated_total(
            metadata,
            revision_id=source_revision.revision_id if source_revision else None,
            blob_hash=source_revision.blob_hash if source_revision else None,
            total=stated_total,
            currencies=(
                _extract_budget_currencies(parsed_payload) if stated_total is not None else None
            ),
            source_locator=getattr(parsed_payload.get("budget"), "stated_total_locator", None),
        )
    if document.document_type == DocumentType.SCHEDULE:
        # The schedule's planned finish as a sourced observation of THIS pinned revision (or
        # the reason there is none): the contract-completion comparator reads it, and the
        # revision stamp lets readers ignore it once another revision is current.
        metadata[SCHEDULE_PLANNED_FINISH_KEY] = await extract_schedule_planned_finish(
            file_parser.excel_parser,
            file_path=file_path,
            file_format=Path(source_revision.blob_key).suffix if source_revision else "",
            document_id=document_id,
            revision_id=source_revision.revision_id if source_revision else None,
            blob_hash=source_revision.blob_hash if source_revision else None,
        )
    record_revision_page_spans(
        metadata, parsed_payload=parsed_payload,
        parsed_text=parsed_text,
        revision_id=source_revision.revision_id if source_revision else None,
        blob_hash=source_revision.blob_hash if source_revision else None,
    )
    if parsed_text:
        metadata["parsed_text"] = parsed_text
        record_revision_parsed_text_digest(
            metadata,
            parsed_text=parsed_text,
            revision_id=source_revision.revision_id if source_revision else None,
        )
        # C3a: parsed_text is overwritten per ingestion; the stamp lets readers serve
        # it only while it is the trusted-current revision's text.
        if source_revision is not None:
            metadata["parsed_text_revision_id"] = str(source_revision.revision_id)
        else:
            metadata.pop("parsed_text_revision_id", None)
        if document.document_type in {
            DocumentType.CONTRACT,
            DocumentType.TECHNICAL_SPEC,
            DocumentType.SPECIFICATION,
        }:
            omissions = (
                technical_requirement_coverage_omissions(
                    parsed_text, revision_id=source_revision.revision_id if source_revision else None
                )
                if document.document_type in {DocumentType.TECHNICAL_SPEC, DocumentType.SPECIFICATION}
                else _contract_clause_coverage_omissions(parsed_text)
            )
            append_document_coverage_omissions(
                metadata,
                revision_id=source_revision.revision_id if source_revision else None,
                omissions=omissions,
            )
            # Technical requirements use the same C3a revision pin, immutable
            # clause IDs and #711 processing fence as contract clauses. They
            # are SOURCE observations only, never verified assessments.
            staged_count = await _stage_contract_clauses(
                session,
                repo,
                document=document,
                tenant_id=tenant_id,
                source_revision=source_revision,
                authority_revision_id=grant.revision_id,
                parsed_text=parsed_text,
                parsed_payload=parsed_payload,
            )
            if document.document_type == DocumentType.CONTRACT:
                contract_clause_count = staged_count
                if staged_count:
                    metadata["contract_clause_count"] = staged_count
            else:
                technical_requirement_count = staged_count
                if staged_count:
                    metadata["technical_requirement_count"] = staged_count
    await repo.update_metadata(tenant_id, document_id, metadata)
    from datetime import UTC, datetime

    await repo.update_status(
        tenant_id,
        document_id,
        DocumentStatus.PARSED_PENDING_ANALYSIS,
        parsed_at=datetime.now(UTC),
    )
    # #711: the single fenced commit. Re-verifies this exact attempt in the
    # SAME transaction as every staged output, then hands the generation
    # over to ANALYSIS. A lost authority raises and nothing is committed.
    await processing_authority.finish_ingestion(session, grant)
    if document.document_type == DocumentType.SCHEDULE and source_revision is not None:
        from src.alerts.adapters.persistence.contract_deadlines import (
            current_date,
            reevaluate_project,
        )

        # Source units and proposals commit together, only while this upload is owned.
        await reevaluate_project(
            session, tenant_id, document.project_id, current_date(), reason="schedule_ingestion",
        )
    await session.commit()

    if contract_clause_count:
        extraction_summary["contract_clauses"] = contract_clause_count
    if technical_requirement_count:
        extraction_summary["technical_requirement_clauses"] = technical_requirement_count

    processing_details = _build_processing_details(extraction_summary)

    try:
        trigger_use_case = TriggerDocumentAnalysisUseCase(
            document_repository=repo,
        )
        trigger_result = await trigger_use_case.execute(
            tenant_id=tenant_id,
            document_id=document_id,
            generation=grant.generation,
        )
        logger.info(
            "document_analysis_trigger_enqueued",
            extra={
                "document_id": str(document_id),
                "task_id": trigger_result.get("task_id"),
                "task_name": trigger_result.get("task_name"),
                "queue": trigger_result.get("queue"),
            },
        )
    except Exception as trigger_error:
        logger.error(
            "document_analysis_trigger_failed",
            exc_info=True,
            extra={"document_id": str(document_id)},
        )
        _dispatch_failed_task(
            tenant_id=str(tenant_id),
            task_type="document_analysis",
            document_id=str(document_id),
            payload={"document_id": str(document_id)},
            error_message=str(trigger_error),
        )
        await _push_trigger_failure_to_dlq(
            tenant_id=tenant_id,
            document_id=document_id,
            error=trigger_error,
        )

    logger.info(
        "document_ingestion_stop_point_reached",
        extra={
            "document_id": str(document_id),
            "processing_stage": processing_details["processing_stage"],
            "analysis_status": processing_details["analysis_status"],
        },
    )
    return {
        "status": "success",
        "document_id": str(document_id),
        "details": processing_details,
    }


class RevisionAuthorityMismatchError(ValueError):
    """The bytes being ingested are not the revision the processing authority pinned."""


async def _stage_contract_clauses(
    session: Any,
    repo: SqlAlchemyDocumentRepository,
    *,
    document: Any,
    tenant_id: TenantId,
    source_revision: DocumentRevision | None,
    authority_revision_id: UUID | None,
    parsed_text: str,
    parsed_payload: dict[str, Any],
) -> int:
    """Stage the pinned revision's clause rows and its immutable snapshot (C3a).

    Rows are bound to exactly the revision the #711 authority pinned (never the
    latest/current one); a retry or reprocess of that revision reuses its rows,
    and the snapshot is built from the persisted rows so its entity ids are the
    row ids. Returns how many rows were inserted (0 on a replay).
    """
    revision_id = source_revision.revision_id if source_revision is not None else None
    if authority_revision_id is not None and authority_revision_id != revision_id:
        raise RevisionAuthorityMismatchError(
            f"authority pinned revision {authority_revision_id}, ingesting {revision_id}"
        )
    if document.document_type in {DocumentType.TECHNICAL_SPEC, DocumentType.SPECIFICATION}:
        extracted = extract_technical_requirement_clauses(
            document_id=document.id,
            project_id=document.project_id,
            tenant_id=tenant_id,
            parsed_text=parsed_text,
            revision_id=revision_id,
        )
    else:
        extracted = _extract_contract_clauses(
            document_id=document.id,
            project_id=document.project_id,
            tenant_id=tenant_id,
            parsed_text=parsed_text,
            parsed_payload=parsed_payload,
            revision_id=revision_id,
        )
    event_repository = SqlAlchemyProjectEventRepository(session)
    prior_events = (
        await event_repository.list_for_project(document.project_id, tenant_id)
        if source_revision is not None
        else []
    )
    persisted = await persist_revision_clauses(
        repo,
        tenant_id=tenant_id,
        document_id=document.id,
        revision_id=revision_id,
        extracted=extracted,
        snapshot=(
            snapshot_clauses_for_revision(revision_id, prior_events)
            if revision_id is not None
            else None
        ),
    )
    if source_revision is not None:
        # The events are bound to the immutable revision this task pinned.
        for temporal_event in await build_revision_analysis_events(
            revision=source_revision,
            clauses=list(persisted.clauses),
            existing_events=prior_events,
        ):
            await event_repository.append(temporal_event)
    return persisted.inserted


async def _record_ingestion_failure(
    *,
    session: Any,
    repo: SqlAlchemyDocumentRepository,
    tenant_id: TenantId,
    document_id: UUID,
    grant: ProcessingAuthority,
    source_revision: DocumentRevision | None,
    error: Exception,
) -> None:
    """Fenced failure path: only the current owner may record ERROR.

    Raises ProcessingAuthorityLost when this attempt no longer owns the
    document; then nothing (event, status, lease) is written.
    """
    await processing_authority.verify_in_transaction(session, grant)
    if source_revision is not None:
        # A retry must not hide this failure behind a mutable document status:
        # persist the revision-bound failure projection before re-raising.
        try:
            async with session.begin_nested():
                await SqlAlchemyProjectEventRepository(session).append(
                    build_revision_processing_failed_event(
                        revision=source_revision,
                        failure_code=_temporal_failure_code(error),
                    )
                )
        except Exception as projection_error:  # pragma: no cover - preserves primary failure
            logger.error(
                "temporal_failure_projection_append_failed document_id=%s revision_id=%s error=%s",
                document_id,
                source_revision.revision_id,
                projection_error,
            )
    await repo.update_status(tenant_id, document_id, DocumentStatus.ERROR, parsing_error=str(error))
    # Release the lease (retryable), so Celery's retry can acquire a new fence.
    await processing_authority.settle(
        session, grant, phase=ProcessingPhase.PENDING, outcome="ingestion_failed", error=str(error)
    )
    await session.commit()


def _authority_for_delivery(
    task: Any, authority: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The recovery authority a delivery may adopt, if any.

    #711: the claimed authority is valid for the FIRST execution only. A
    Celery retry (``retries > 0``) is a new attempt after the previous one
    released its lease, so it acquires normally -- acquire never takes over
    from a valid owner. A redelivered copy of the first execution keeps the
    claimed authority and can adopt it at most once.
    """
    retries = int(getattr(getattr(task, "request", None), "retries", 0) or 0)
    return None if retries > 0 else authority


async def _run_document_processing_task_lifecycle(
    *,
    document_id: UUID,
    revision_id: UUID | None,
    generation: int | None = None,
    authority: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    # #711: the heartbeat now starts inside _process, once authority is held.
    return await _process(
        document_id, revision_id, generation=generation, authority=authority
    )


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    # A task that burned its whole time budget is not retried automatically:
    # the user decides (the document is left ERROR with a retry message).
    dont_autoretry_for=TIME_LIMIT_ERRORS,
    retry_kwargs={"max_retries": 3},
    retry_backoff=True,
    retry_backoff_max=60,
    task_track_started=True,
    acks_late=True,
    reject_on_worker_lost=True,
    queue=QUEUE_INGESTION,
    soft_time_limit=INGESTION_LIMITS.soft,
    time_limit=INGESTION_LIMITS.hard,
)
def process_document_async(
    self: Any,
    document_id: str,
    revision_id: str | None = None,
    generation: int | None = None,
    authority: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Asynchronously processes a document using the appropriate parser.

    Args:
        document_id: The unique ID of the document to process. The task
                     retrieves the file path and other info from the database.
        revision_id: The immutable revision to read. Messages without it (legacy
                     producers, reprocess) read the document's current revision.
        generation: #711 processing generation the producer started (reupload /
                    reprocess). A message for an older generation is refused.
        authority: #711 exact authority claimed by the recovery sweep; adopted
                   once, never re-minted by a redelivered copy.
    """
    logger.info(
        "Starting document processing for task_id: %s, document_id: %s, revision_id: %s",
        self.request.id,
        document_id,
        revision_id,
    )
    progress = _TaskProgress()
    token = _TASK_PROGRESS.set(progress)
    try:
        return run_async_db_task(
            _run_document_processing_task_lifecycle(
                document_id=UUID(document_id),
                revision_id=UUID(revision_id) if revision_id is not None else None,
                generation=generation,
                authority=_authority_for_delivery(self, authority),
            )
        )
    except TIME_LIMIT_ERRORS:
        return _finish_ingestion_time_limit(document_id=UUID(document_id), progress=progress)
    finally:
        _TASK_PROGRESS.reset(token)


async def _record_ingestion_time_limit(document_id: UUID, progress: _TaskProgress) -> None:
    """Record the timeout through the fenced failure path, in a fresh loop."""
    grant, tenant_id = progress.grant, progress.tenant_id
    if grant is None or tenant_id is None:
        return
    await init_db()
    async with get_raw_session() as session:
        repo = SqlAlchemyDocumentRepository(session=session)
        try:
            await _record_ingestion_failure(
                session=session,
                repo=repo,
                tenant_id=tenant_id,
                document_id=document_id,
                grant=grant,
                source_revision=progress.source_revision,
                error=ProcessingTimeLimitExceeded(),
            )
            progress.failure_recorded = True
        except ProcessingAuthorityLost:
            # Someone else owns the document now; never overwrite their state.
            await session.rollback()


def _finish_ingestion_time_limit(
    *, document_id: UUID, progress: _TaskProgress
) -> dict[str, Any]:
    """Soft limit hit: leave the document ERROR (retryable), never PARSING."""
    logger.error(
        "document_ingestion_time_limit_exceeded",
        extra={"document_id": str(document_id), "already_recorded": progress.failure_recorded},
    )
    if not progress.failure_recorded and progress.grant is not None:
        try:
            run_async_db_task(_record_ingestion_time_limit(document_id, progress))
        except Exception:  # noqa: BLE001 - the stale-processing reconciler is the backstop
            logger.exception(
                "document_ingestion_time_limit_record_failed",
                extra={"document_id": str(document_id)},
            )
    return {
        "status": "time_limit_exceeded",
        "stage": "ingestion",
        "document_id": str(document_id),
        "message": PROCESSING_TIME_LIMIT_MESSAGE_ES,
        "recorded": progress.failure_recorded,
    }


async def _close_document_analysis_task_resources(*, primary_error: Exception | None) -> None:
    """Close task-owned async resources before the task event loop terminates."""
    cleanup_error: Exception | None = None
    for resource_name, close_resource in (
        ("checkpointer", close_checkpointer_resources),
        ("database", close_db),
    ):
        try:
            await close_resource()
        except Exception as error:  # pragma: no cover - exercised at runtime boundaries
            logger.exception(
                "document_analysis_task_resource_cleanup_failed",
                extra={"resource": resource_name},
            )
            if cleanup_error is None:
                cleanup_error = error

    if cleanup_error is not None and primary_error is None:
        raise cleanup_error


async def _run_document_analysis_task_lifecycle(
    *,
    tenant_id: TenantId,
    document_id: UUID,
    route_rag_unavailable_to_dlq: bool,
    automatic_retry_available: bool,
    generation: int | None = None,
    authority: Mapping[str, Any] | None = None,
    n4_only_pilot: bool = False,
) -> dict[str, Any]:
    """Own every loop-bound analysis resource for one Celery task invocation.

    #711: the lease heartbeat runs inside _run_document_analysis, bound to
    the exact authority it obtained.
    """
    primary_error: Exception | None = None
    try:
        return await _run_document_analysis(
            tenant_id=tenant_id,
            document_id=document_id,
            automatic_retry_available=automatic_retry_available,
            generation=generation,
            authority=authority,
            n4_only_pilot=n4_only_pilot,
        )
    except AnalysisIncompleteRetryableError as error:
        primary_error = error
        if not automatic_retry_available:
            try:
                await _push_trigger_failure_to_dlq(
                    tenant_id=tenant_id,
                    document_id=document_id,
                    error=error,
                )
            except Exception:
                logger.exception(
                    "document_analysis_final_retry_dlq_persistence_failed",
                    extra={
                        "tenant_id": str(tenant_id),
                        "document_id": str(document_id),
                    },
                )
        raise
    except RagChunksUnavailableError as error:
        if not route_rag_unavailable_to_dlq:
            primary_error = error
            raise

        logger.error(
            "document_analysis_rag_chunks_unavailable",
            extra={"tenant_id": str(tenant_id), "document_id": str(document_id)},
        )
        await _push_trigger_failure_to_dlq(
            tenant_id=tenant_id,
            document_id=document_id,
            error=error,
        )
        return {
            "status": "routed_to_dlq",
            "document_id": str(document_id),
            "reason": "rag_chunks_unavailable",
        }
    except Exception as error:
        primary_error = error
        logger.exception(
            "document_analysis_task_failed",
            extra={"tenant_id": str(tenant_id), "document_id": str(document_id)},
        )
        try:
            await _push_trigger_failure_to_dlq(
                tenant_id=tenant_id,
                document_id=document_id,
                error=error,
            )
        except Exception:
            # The graph/analysis error is the primary outcome; DLQ failure is observable
            # but must not replace it while the task-owned loop is still being unwound.
            logger.exception(
                "document_analysis_failure_dlq_persistence_failed",
                extra={"tenant_id": str(tenant_id), "document_id": str(document_id)},
            )
        raise
    finally:
        await _close_document_analysis_task_resources(primary_error=primary_error)


@celery_app.task(
    name="documents.analyze_document_n4_only_pilot",
    bind=True,
    task_track_started=True,
    queue=QUEUE_ANALYSIS,
    soft_time_limit=ANALYSIS_LIMITS.soft,
    time_limit=ANALYSIS_LIMITS.hard,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_document_n4_only_pilot_async(
    self: Any, tenant_id: str, document_id: str,
    generation: int | None = None, authority: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """No automatic retry/duplicate provider call after an unknown charge."""
    if generation is None:
        raise ValueError("N4-only pilot requires a pinned generation")
    normalized_tenant_id = require_tenant_id(tenant_id)
    progress = _TaskProgress()
    token = _TASK_PROGRESS.set(progress)
    try:
        return asyncio.run(_run_document_analysis_task_lifecycle(
            tenant_id=normalized_tenant_id,
            document_id=UUID(document_id),
            route_rag_unavailable_to_dlq=True,
            automatic_retry_available=False,
            generation=generation,
            authority=_authority_for_delivery(self, authority),
            n4_only_pilot=True,
        ))
    except TIME_LIMIT_ERRORS:
        return _finish_analysis_time_limit(
            tenant_id=normalized_tenant_id, document_id=UUID(document_id), progress=progress
        )
    finally:
        _TASK_PROGRESS.reset(token)


@celery_app.task(
    name="documents.analyze_document",
    bind=True,
    task_track_started=True,
    queue=QUEUE_ANALYSIS,
    soft_time_limit=ANALYSIS_LIMITS.soft,
    time_limit=ANALYSIS_LIMITS.hard,
    **ANALYSIS_TASK_RETRY_OPTIONS,
)
def process_document_analysis_async(
    self: Any,
    tenant_id: str,
    document_id: str,
    generation: int | None = None,
    authority: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full document analysis after parsing; persists via graph N17.

    #711: ``generation`` pins the generation whose ingestion handed over;
    ``authority`` is the exact grant a recovery sweep claimed (adopted once).
    """
    logger.info(
        "Starting document analysis for task_id: %s, document_id: %s",
        self.request.id,
        document_id,
    )
    normalized_tenant_id = require_tenant_id(tenant_id)
    retries = int(getattr(self.request, "retries", 0))
    authority = _authority_for_delivery(self, authority)
    progress = _TaskProgress()
    token = _TASK_PROGRESS.set(progress)
    try:
        return asyncio.run(
            _run_document_analysis_task_lifecycle(
                tenant_id=normalized_tenant_id,
                document_id=UUID(document_id),
                route_rag_unavailable_to_dlq=retries >= RAG_READINESS_MAX_RETRIES,
                automatic_retry_available=retries < ANALYSIS_MAX_RETRIES,
                generation=generation,
                authority=authority,
            )
        )
    except RagChunksUnavailableError as error:
        countdown = 2**retries
        logger.warning(
            "document_analysis_rag_chunks_retrying",
            extra={
                "tenant_id": tenant_id,
                "document_id": document_id,
                "task_id": self.request.id,
                "retry": retries + 1,
                "countdown_seconds": countdown,
            },
        )
        raise self.retry(
            exc=error,
            countdown=countdown,
            max_retries=RAG_READINESS_MAX_RETRIES,
        )
    except TIME_LIMIT_ERRORS:
        return _finish_analysis_time_limit(
            tenant_id=normalized_tenant_id, document_id=UUID(document_id), progress=progress
        )
    finally:
        _TASK_PROGRESS.reset(token)


process_document_analysis_async.queue = QUEUE_ANALYSIS
process_document_analysis_async.name = "documents.analyze_document"
