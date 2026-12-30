"""Persist the existing parser's BC3 leaves in the fenced ingestion transaction."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.budget_forecast.source import BudgetSourceError, parse_bc3_budget
from src.budget_forecast.summary import SourceLine
from src.temporal.domain.document_revision import DocumentRevision

_SCOPE = """
    tenant_id = :tenant_id AND project_id = :project_id
    AND document_id = :document_id AND revision_id = :revision_id
"""
_DELETE = text(f"DELETE FROM public.budget_forecast_bc3_lines WHERE {_SCOPE}")
_INSERT = text("""
    INSERT INTO public.budget_forecast_bc3_lines
      (tenant_id, project_id, document_id, revision_id, blob_hash, item_code,
       description, amount, currency, locator)
    VALUES (:tenant_id, :project_id, :document_id, :revision_id, :blob_hash, :item_code,
            :description, :amount, :currency, :locator)
""")
_READ = text(f"""
    SELECT item_code, description, amount, currency, locator
      FROM public.budget_forecast_bc3_lines WHERE {_SCOPE} AND blob_hash = :blob_hash
    ORDER BY item_code
""")


async def stage_parsed_bc3_budget(
    session: AsyncSession,
    revision: DocumentRevision,
    payload: Any,
) -> str | None:
    """Accept only adapter output from the immutable, verified BC3 revision.

    Missing detail in a third-party parser is not prior evidence: do not keep
    staged rows from a previously successful attempt when the current parse is invalid.
    Return a stable reason without preventing ordinary document ingestion.
    """
    scope = {
        "tenant_id": revision.tenant_id,
        "project_id": revision.project_id,
        "document_id": revision.document_id,
        "revision_id": revision.revision_id,
    }
    await session.execute(_DELETE, scope)
    try:
        if not isinstance(payload, Mapping):
            raise BudgetSourceError("unsupported_parsed_bc3_budget")
        lines = parse_bc3_budget(payload)
    except BudgetSourceError as exc:
        return exc.code
    for start in range(0, len(lines), 250):
        await session.execute(
            _INSERT,
            [
                {
                    **scope,
                    "blob_hash": revision.blob_hash,
                    "item_code": line.item_code,
                    "description": line.description,
                    "amount": line.amount,
                    "currency": line.currency,
                    "locator": line.locator,
                }
                for line in lines[start : start + 250]
            ],
        )
    return None


async def read_parsed_bc3_budget(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    document_id: UUID,
    revision_id: UUID,
    blob_hash: str,
) -> list[SourceLine]:
    rows = (
        await session.execute(
            _READ,
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "document_id": document_id,
                "revision_id": revision_id,
                "blob_hash": blob_hash,
            },
        )
    ).mappings()
    return [
        SourceLine(
            row["item_code"],
            row["description"],
            row["amount"],
            row["currency"],
            None,
            None,
            row["locator"],
        )
        for row in rows
    ]
