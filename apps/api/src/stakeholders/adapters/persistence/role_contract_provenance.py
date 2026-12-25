"""Internal check of exact D5 source bindings. This module does not authorize D5.

The caller must have an authenticated, specifically authorized project operation
and obtain the expected bindings from a server-owned source manifest, never a
request body. No such caller or manifest issuer is wired here. Do not use this
check as a proxy for either, or as proof that an extraction covered a contract.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Row
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

MAX_CLAUSES = 120
MAX_CLAUSE_CHARS = 12_000
MAX_SOURCE_CHARS = 120_000
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Unicode whitespace and two common extraction artifacts, independent of DB locale.
_BLANK_CHARS = " \t\n\r\v\f\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
_BLANK_CHARS += "\u2007\u2008\u2009\u200a\u200b\u2028\u2029\u202f\u205f\u3000\ufeff"


class RoleContractProvenanceUnavailable(ValueError):
    """The exact source is not available; messages must never contain source data."""


@dataclass(frozen=True, slots=True)
class ExpectedClause:
    clause_id: UUID
    text_sha256: str


@dataclass(frozen=True, slots=True)
class ExpectedContract:
    document_id: UUID
    revision_id: UUID
    blob_sha256: str
    artifact_id: UUID
    artifact_version: int
    artifact_sha256: str
    clauses: tuple[ExpectedClause, ...]


_TENANT = text("SELECT current_setting('app.current_tenant', true)")

# Check the exact active trusted row; uniqueness of the active trusted artifact is
# enforced by uq_document_artifacts_active_document. Inactive and proposed rows
# are not authority, even when they bind to the same revision as the approved row.
# The active row is what the real trust writer must update to supersede it.
# Document/revision locks conflict with FK key-share locks, fencing not just
# changes to matching clauses but new incoming clauses until use completes.
_SOURCE = text("""
    SELECT a.artifact_id
    FROM public.document_artifacts a
    JOIN public.documents d ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                           AND d.project_id = a.project_id
    JOIN public.document_revisions r ON r.revision_id = a.document_revision_id
        AND r.document_id = d.id AND r.tenant_id = d.tenant_id AND r.project_id = d.project_id
    WHERE a.tenant_id = :tenant AND a.project_id = :project AND a.document_id = :document
        AND d.document_type::text = 'contract'
        AND a.document_revision_id = :revision AND r.blob_hash = :blob_sha256
        AND a.artifact_id = :artifact AND a.artifact_version = :version
        AND a.artifact_hash = :artifact_sha256
        AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
    FOR SHARE OF a NOWAIT
    FOR UPDATE OF d, r NOWAIT
""")

# No source text, clause title, code or extraction metadata crosses the SQL
# boundary. Whitespace-only and absent text are errors, not filtered rows.
_CLAUSES = text("""
    SELECT c.id, char_length(c.full_text) AS chars,
           CASE WHEN char_length(c.full_text) BETWEEN 1 AND :max_chars
                       AND btrim(c.full_text, :blank_chars) <> ''
                THEN encode(sha256(convert_to(c.full_text, 'UTF8')), 'hex')
           END AS text_sha256
    FROM public.clauses c
    WHERE c.tenant_id = :tenant AND c.project_id = :project
        AND c.document_id = :document AND c.revision_id = :revision
    ORDER BY c.id
    LIMIT :max_rows
    FOR SHARE OF c NOWAIT
""")


def _validate_expected(expected: Sequence[ExpectedContract]) -> None:
    if not expected or any(not source.clauses for source in expected):
        raise RoleContractProvenanceUnavailable("contract_manifest_incomplete")
    if sum(len(source.clauses) for source in expected) > MAX_CLAUSES:
        raise RoleContractProvenanceUnavailable("contract_source_too_large")
    if len({source.document_id for source in expected}) != len(expected):
        raise RoleContractProvenanceUnavailable("contract_manifest_ambiguous")
    for source in expected:
        if len({clause.clause_id for clause in source.clauses}) != len(source.clauses):
            raise RoleContractProvenanceUnavailable("contract_manifest_ambiguous")
        if (
            source.artifact_version < 1
            or not _SHA256.fullmatch(source.blob_sha256)
            or not _SHA256.fullmatch(source.artifact_sha256)
            or any(not _SHA256.fullmatch(clause.text_sha256) for clause in source.clauses)
        ):
            raise RoleContractProvenanceUnavailable("contract_manifest_invalid")


def _verify_clause_rows(
    source: ExpectedContract,
    rows: Sequence[Row[tuple[UUID, int | None, str | None]]],
    total_rows: int,
    total_chars: int,
) -> tuple[int, int]:
    total_rows += len(rows)
    observed: dict[UUID, str] = {}
    for clause_id, chars, digest in rows:
        if total_rows > MAX_CLAUSES or (chars is not None and chars > MAX_CLAUSE_CHARS):
            raise RoleContractProvenanceUnavailable("contract_source_too_large")
        if chars is None or digest is None:
            raise RoleContractProvenanceUnavailable("contract_clause_unavailable")
        total_chars += chars
        observed[clause_id] = digest
    if total_chars > MAX_SOURCE_CHARS:
        raise RoleContractProvenanceUnavailable("contract_source_too_large")
    if observed != {clause.clause_id: clause.text_sha256 for clause in source.clauses}:
        raise RoleContractProvenanceUnavailable("contract_clause_manifest_mismatch")
    return total_rows, total_chars


async def require_locked_role_contract_provenance(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    expected: tuple[ExpectedContract, ...],
) -> None:
    """Check exact metadata and clause hashes, and hold row locks to transaction end.

    This is a precondition for same-transaction internal use, not a capability
    or a lease across transactions. A caller must roll back on any failure and
    must have separate authority for its action. Returning nothing is deliberate:
    even metadata, clause digests and lengths are not provider payloads.
    """
    if not session.in_transaction():
        raise RoleContractProvenanceUnavailable("contract_source_transaction_required")
    _validate_expected(expected)
    try:
        if await session.scalar(_TENANT) != str(tenant_id):
            raise RoleContractProvenanceUnavailable("approved_contract_unavailable")
        total_rows = total_chars = 0
        for source in sorted(expected, key=lambda binding: binding.document_id):
            scope = {
                "tenant": tenant_id,
                "project": project_id,
                "document": source.document_id,
                "revision": source.revision_id,
            }
            artifact = await session.scalar(
                _SOURCE,
                {
                    **scope,
                    "blob_sha256": source.blob_sha256,
                    "artifact": source.artifact_id,
                    "version": source.artifact_version,
                    "artifact_sha256": source.artifact_sha256,
                },
            )
            if artifact is None:
                raise RoleContractProvenanceUnavailable("approved_contract_unavailable")
            rows = (
                await session.execute(
                    _CLAUSES,
                    {
                        **scope,
                        "max_chars": MAX_CLAUSE_CHARS,
                        "blank_chars": _BLANK_CHARS,
                        "max_rows": MAX_CLAUSES - total_rows + 1,
                    },
                )
            ).all()
            total_rows, total_chars = _verify_clause_rows(source, rows, total_rows, total_chars)
    except DBAPIError:
        # Do not report driver diagnostics or parameters. The failed transaction
        # remains the caller's to roll back and no source has been returned.
        raise RoleContractProvenanceUnavailable("contract_source_check_failed") from None
