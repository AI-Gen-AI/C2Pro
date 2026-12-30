"""Closed projection of the persisted clause inventory inside PostgreSQL.

SQL inspects existing source rows in place. It never returns any raw text,
clause heading, metadata, name, quote, arbitrary role or table content.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from src.stakeholders.adapters.persistence.role_contract_provenance import (
    _BLANK_CHARS,
    MAX_CLAUSE_CHARS,
    MAX_CLAUSES,
    MAX_SOURCE_CHARS,
    ExpectedClause,
    ExpectedContract,
    RoleContractProvenanceUnavailable,
)
from src.stakeholders.application.role_contract_evidence import (
    ContractRoleEvidence,
    ContractRoleLabel,
    ContractRoleLocation,
)

# Full-clause matches only. Abstain on names, entity designations, negation,
# conditions, unsupported languages, mixed roles or accompanying sentences.
# Coverage of the inventory is not evidence of completeness of the recognizer.
# These bot-authored constant patterns are never interpolated from a request.
_ROLE_PATTERNS = {
    ContractRoleLabel.CONTRACTOR: "contratista|contractor",
    ContractRoleLabel.QUALITY: "responsable de calidad|quality lead",
    ContractRoleLabel.SITE_SAFETY: "coordinador(a)? de seguridad y salud|site safety coordinator",
    ContractRoleLabel.RELEASE_GOVERNANCE: "responsable de despliegues|release lead",
    ContractRoleLabel.OPERATIONS_HANDOVER: "responsable de entrega a operaciones|operations handover lead",
}
_ROLE_BRANCHES = "\n".join(
    "WHEN normalized ~ '^(se designa como|the designated role is) ("
    + terms
    + r")[.]?$' THEN '"
    + role.value
    + "'"
    for role, terms in _ROLE_PATTERNS.items()
)

# Resource checks occur before source text hashing and heavy expansion. We use
# the same ASCII/Unicode whitespace inventory as the provenance precondition.
# Page observations are revision-, blob- and text-bound. Every observed block
# must be valid, and every non-whitespace character must be covered by both
# the page-block map and the persisted clause inventory. Missing/excluded PDF
# pages, multi-page clauses, unpinned or altered slices all fail closed.
_SQL = text(f"""
WITH source AS MATERIALIZED (
    SELECT a.artifact_id, a.artifact_version, a.artifact_hash, r.blob_hash,
           d.document_metadata ->> 'parsed_text' AS parsed,
           d.document_metadata -> 'parsed_text_page_spans_by_revision'
               -> CAST(:revision AS uuid)::text AS pages,
           d.document_metadata -> 'n12_parsed_text_sha256_by_revision'
               ->> CAST(:revision AS uuid)::text AS parsed_hash
    FROM public.documents d
    JOIN public.document_revisions r ON r.document_id = d.id AND r.tenant_id = d.tenant_id
          AND r.project_id = d.project_id AND r.revision_id = :revision
    JOIN public.document_artifacts a ON a.document_id = d.id AND a.tenant_id = d.tenant_id
          AND a.project_id = d.project_id AND a.document_revision_id = r.revision_id
    WHERE d.id = :document AND d.tenant_id = :tenant AND d.project_id = :project
          AND d.document_type::text = 'contract'
          AND lower(d.file_format) = '.pdf'
          AND d.document_metadata ->> 'parsed_text_revision_id' = CAST(:revision AS uuid)::text
          AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
    FOR UPDATE OF d, r NOWAIT
    FOR SHARE OF a NOWAIT
), checked AS MATERIALIZED (
    SELECT *, CASE WHEN pages ->> 'source_pages' ~ '^[1-9][0-9]{{0,3}}$'
                   AND jsonb_typeof(pages -> 'source_pages') = 'number'
                   THEN (pages ->> 'source_pages')::integer END AS page_count
    FROM source
    WHERE length(parsed) BETWEEN 1 AND :max_source
      AND pages ->> 'revision_id' = CAST(:revision AS uuid)::text
      AND pages ->> 'blob_hash' = blob_hash
      AND pages ->> 'origin' = 'pdf_file_parser' AND pages ->> 'status' = 'OBSERVED_ONLY'
      AND pages ->> 'parsed_text_sha256' = parsed_hash
), pinned AS MATERIALIZED (
    SELECT * FROM checked
    WHERE parsed_hash = encode(sha256(convert_to(parsed, 'UTF8')), 'hex')
      AND page_count IS NOT NULL
      AND CASE WHEN jsonb_typeof(pages -> 'spans') = 'array'
               THEN jsonb_array_length(pages -> 'spans') BETWEEN 1 AND 12000 ELSE false END
      AND CASE WHEN jsonb_typeof(pages -> 'pages') = 'array'
               THEN jsonb_array_length(pages -> 'pages') = page_count ELSE false END
), blocks AS MATERIALIZED (
    SELECT CASE WHEN jsonb_typeof(item -> 'page') = 'number' AND item ->> 'page' ~ '^[1-9][0-9]{{0,3}}$'
                THEN (item ->> 'page')::integer END AS page,
           CASE WHEN jsonb_typeof(item -> 'start_offset') = 'number' AND item ->> 'start_offset' ~ '^[0-9]{{1,6}}$'
                THEN (item ->> 'start_offset')::integer END AS lo,
           CASE WHEN jsonb_typeof(item -> 'end_offset') = 'number' AND item ->> 'end_offset' ~ '^[0-9]{{1,6}}$'
                THEN (item ->> 'end_offset')::integer END AS hi,
           (item -> 'page_verified' = 'true'::jsonb AND item ->> 'method' IN ('NATIVE', 'OCR')) AS usable
    FROM pinned s CROSS JOIN LATERAL jsonb_array_elements(s.pages -> 'spans') AS item
), page_diagnostics AS MATERIALIZED (
    SELECT CASE WHEN jsonb_typeof(item -> 'page') = 'number' AND item ->> 'page' ~ '^[1-9][0-9]{{0,3}}$'
                THEN (item ->> 'page')::integer END AS page,
           (item ->> 'status' IN ('NATIVE_TEXT', 'OCR_ONLY', 'OCR_AUGMENTED', 'OCR_DUPLICATE_IGNORED')) AS usable
    FROM pinned s CROSS JOIN LATERAL jsonb_array_elements(s.pages -> 'pages') AS item
), ordered_blocks AS (
    SELECT *, lag(hi, 1, 0) OVER w AS prior_hi, lag(page, 1, 1) OVER w AS prior_page
    FROM blocks WINDOW w AS (ORDER BY lo, hi, page)
), safe_pages AS MATERIALIZED (
    SELECT s.* FROM pinned s
    WHERE (SELECT count(DISTINCT page) FROM blocks) = s.page_count
      AND (SELECT count(DISTINCT page) FROM page_diagnostics) = s.page_count
      AND NOT EXISTS (SELECT 1 FROM page_diagnostics p
           WHERE (p.page BETWEEN 1 AND s.page_count AND p.usable) IS NOT TRUE)
      AND NOT EXISTS (SELECT 1 FROM ordered_blocks b
           WHERE CASE WHEN (b.usable AND b.page BETWEEN b.prior_page AND s.page_count
                        AND b.lo BETWEEN b.prior_hi AND b.hi - 1 AND b.hi <= length(s.parsed)) IS TRUE
                  THEN btrim(substr(s.parsed, b.prior_hi + 1, b.lo - b.prior_hi), :blank_chars) <> ''
                  ELSE true END)
      AND btrim(substr(s.parsed, (SELECT max(hi) + 1 FROM blocks)), :blank_chars) = ''
), clauses AS MATERIALIZED (
    SELECT c.id, c.full_text, c.text_start_offset AS lo, c.text_end_offset AS hi
    FROM public.clauses c JOIN safe_pages s ON true
    WHERE c.tenant_id = :tenant AND c.project_id = :project
      AND c.document_id = :document AND c.revision_id = :revision
    ORDER BY c.id LIMIT :max_rows
    FOR SHARE OF c NOWAIT
), ordered_clauses AS (
    SELECT *, lag(hi, 1, 0) OVER (ORDER BY lo, hi, id) AS prior_hi FROM clauses
), located AS MATERIALIZED (
    SELECT c.*, (SELECT min(page) FROM blocks WHERE hi > c.lo AND lo < c.hi) AS page,
           (SELECT count(DISTINCT page) FROM blocks WHERE hi > c.lo AND lo < c.hi) AS page_count
    FROM ordered_clauses c
), whole AS MATERIALIZED (
    SELECT s.* FROM safe_pages s
    WHERE (SELECT count(*) FROM clauses) BETWEEN 1 AND :max_clauses
      AND NOT EXISTS (SELECT 1 FROM located c WHERE CASE WHEN (
            c.page_count = 1 AND c.lo BETWEEN c.prior_hi AND c.hi - 1
            AND c.hi <= length(s.parsed) AND length(c.full_text) BETWEEN 1 AND :max_clause
          ) IS TRUE THEN (
            btrim(c.full_text, :blank_chars) = ''
            OR c.full_text <> substr(s.parsed, c.lo + 1, c.hi - c.lo)
            OR btrim(substr(s.parsed, c.prior_hi + 1, c.lo - c.prior_hi), :blank_chars) <> ''
          ) ELSE true END)
      AND btrim(substr(s.parsed, (SELECT max(hi) + 1 FROM clauses)), :blank_chars) = ''
), projection AS (
    SELECT s.artifact_id, s.artifact_version, s.artifact_hash, s.blob_hash,
           c.id, c.page, length(s.parsed) AS source_chars, encode(sha256(convert_to(c.full_text, 'UTF8')), 'hex') AS digest,
           lower(regexp_replace(regexp_replace(c.full_text,
               '^(clause|section|cláusula|artículo) [0-9]{{1,3}}([.][0-9]{{1,3}}){{0,6}}([.:]?' || chr(10) || '|:[[:space:]]+)', '', 'i'),
               '[[:space:]]+', ' ', 'g')) AS normalized
    FROM whole s CROSS JOIN located c
)
SELECT artifact_id, artifact_version, artifact_hash, blob_hash, id, digest, page, source_chars,
       CASE {_ROLE_BRANCHES} END AS role
FROM projection ORDER BY id
""")


@dataclass(frozen=True, slots=True)
class ClosedContractInventory:
    binding: ExpectedContract
    source_chars: int
    pages: tuple[ContractRoleLocation, ...]
    recognized: tuple[ContractRoleEvidence, ...]


async def load_locked_closed_inventory(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    document_id: UUID,
    revision_id: UUID,
) -> ClosedContractInventory:
    """Internal only: an authenticated caller must already prove project authority."""
    if not session.in_transaction():
        raise RoleContractProvenanceUnavailable("contract_source_transaction_required")
    try:
        if await session.scalar(text("SELECT current_setting('app.current_tenant', true)")) != str(
            tenant_id
        ):
            raise RoleContractProvenanceUnavailable("approved_contract_unavailable")
        rows = (
            await session.execute(
                _SQL,
                {
                    "tenant": tenant_id,
                    "project": project_id,
                    "document": document_id,
                    "revision": revision_id,
                    "max_source": MAX_SOURCE_CHARS,
                    "max_rows": MAX_CLAUSES + 1,
                    "max_clauses": MAX_CLAUSES,
                    "max_clause": MAX_CLAUSE_CHARS,
                    "blank_chars": _BLANK_CHARS,
                },
            )
        ).all()
    except DBAPIError:
        raise RoleContractProvenanceUnavailable("contract_source_check_failed") from None
    if not rows:
        raise RoleContractProvenanceUnavailable("contract_inventory_unavailable")
    first = rows[0]
    return ClosedContractInventory(
        binding=ExpectedContract(
            document_id,
            revision_id,
            first.blob_hash,
            first.artifact_id,
            first.artifact_version,
            first.artifact_hash,
            tuple(ExpectedClause(row.id, row.digest) for row in rows),
        ),
        source_chars=first.source_chars,
        pages=tuple(ContractRoleLocation(row.id, row.page) for row in rows),
        recognized=tuple(
            ContractRoleEvidence(
                ContractRoleLabel(row.role), ContractRoleLocation(row.id, row.page)
            )
            for row in rows
            if row.role is not None
        ),
    )
