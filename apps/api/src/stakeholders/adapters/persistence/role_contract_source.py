"""TS-JV1-ROLE-SOURCE-001: verified contract authority and strict N2 privacy for D5.

No N6 fallback, no model transport, no write. Only the text of a revision-bound clause enters the
privacy stages. Titles, people assigned manually, and extraction metadata never feed this reader.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from src.anonymizer.application.anonymization_service import (
    AnonymizationConfig,
    AnonymizationService,
    AnonymizationStrategy,
)
from src.anonymizer.domain.pii_detector_service import PiiDetectorService, PiiType
from src.core.privacy.anonymizer import PiiAnonymizationUnavailable, get_anonymizer
from src.core.tenants.types import require_tenant_id
from src.stakeholders.application.role_contract_evidence import (
    ContractRoleExcerpt,
    ContractRoleLocator,
    ContractRoleSourceUnavailable,
)
from src.temporal.adapters.persistence.current_revision_sql import current_revision_lateral

_MAX_CLAUSES = 120
_MAX_CLAUSE_CHARS = 12_000
_MAX_SOURCE_CHARS = 120_000
_CLAUSE_CODE = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){0,6}[a-z]?", re.IGNORECASE | re.ASCII)
_N2_CONFIG = AnonymizationConfig(strategies=dict.fromkeys(PiiType, AnonymizationStrategy.REDACT))

# Reuse the C3a resolver, but require its explicit `trusted` branch: a single legacy, proposed or
# lineage-unbound revision is not enough for D5. Never use the fallback for unbound clause rows.
# d.document_type=contract also covers amendments classified into that family, without guessing
# authority from document names or promoting other document families.
_QUERY = text(f"""
    SELECT d.id AS document_id, cur.revision_id, c.id AS clause_id, c.clause_code,
           CASE WHEN length(c.full_text) <= :max_chars THEN c.full_text END AS full_text,
           length(c.full_text) AS source_chars
    FROM public.documents d
    CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
    JOIN public.document_revisions rv ON rv.revision_id = cur.revision_id
        AND rv.document_id = d.id AND rv.project_id = d.project_id AND rv.tenant_id = d.tenant_id
    JOIN public.clauses c ON c.document_id = d.id AND c.revision_id = rv.revision_id
        AND c.project_id = d.project_id AND c.tenant_id = d.tenant_id
    WHERE d.tenant_id = :tenant_id AND d.project_id = :project_id
        AND d.document_type::text = 'contract' AND cur.trusted
        AND EXISTS (
            SELECT 1 FROM public.document_artifacts a
            WHERE a.document_id = d.id AND a.document_revision_id = rv.revision_id
                AND a.project_id = d.project_id AND a.tenant_id = d.tenant_id
                AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
        )
        AND NULLIF(BTRIM(c.full_text), '') IS NOT NULL
    ORDER BY d.id, c.text_start_offset NULLS LAST, c.id
    LIMIT :max_rows
""")


def _bounded_texts(rows: Sequence[RowMapping]) -> list[str]:
    if not rows:
        raise ContractRoleSourceUnavailable("approved_contract_unavailable")
    if len(rows) > _MAX_CLAUSES:
        raise ContractRoleSourceUnavailable("contract_source_too_large")
    texts: list[str] = []
    total = 0
    for row in rows:
        value = row["full_text"]
        source_chars = row.get("source_chars")
        if isinstance(source_chars, int) and source_chars > _MAX_CLAUSE_CHARS:
            raise ContractRoleSourceUnavailable("contract_source_too_large")
        if not isinstance(value, str) or not value.strip():
            raise ContractRoleSourceUnavailable("contract_clause_unavailable")
        total += len(value)
        if len(value) > _MAX_CLAUSE_CHARS or total > _MAX_SOURCE_CHARS:
            raise ContractRoleSourceUnavailable("contract_source_too_large")
        texts.append(value)
    return texts


def _locator(row: RowMapping) -> ContractRoleLocator:
    code = row["clause_code"]
    return ContractRoleLocator(
        document_id=cast(UUID, row["document_id"]),
        revision_id=cast(UUID, row["revision_id"]),
        clause_id=cast(UUID, row["clause_id"]),
        clause=code if isinstance(code, str) and _CLAUSE_CODE.fullmatch(code) else None,
    )


class SqlAlchemyRoleContractSource:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._n2 = AnonymizationService(pii_detector=PiiDetectorService())

    async def load(self, *, tenant_id: UUID, project_id: UUID) -> tuple[ContractRoleExcerpt, ...]:
        rows = (
            (
                await self._session.execute(
                    _QUERY,
                    {
                        "tenant_id": require_tenant_id(tenant_id),
                        "project_id": project_id,
                        "max_chars": _MAX_CLAUSE_CHARS,
                        "max_rows": _MAX_CLAUSES + 1,
                    },
                )
            )
            .mappings()
            .all()
        )
        texts = _bounded_texts(rows)
        excerpts: list[ContractRoleExcerpt] = []
        for row, source in zip(rows, texts, strict=True):
            sanitized = await self._anonymize(source)
            excerpts.append(ContractRoleExcerpt(locator=_locator(row), sanitized_text=sanitized))
        return tuple(excerpts)

    async def _anonymize(self, source: str) -> str:
        try:
            redacted = await self._n2.anonymize(source, _N2_CONFIG)
            return get_anonymizer().anonymize_document(redacted, require_ner=True).anonymized_text
        except PiiAnonymizationUnavailable:
            raise ContractRoleSourceUnavailable("anonymization_unavailable") from None
