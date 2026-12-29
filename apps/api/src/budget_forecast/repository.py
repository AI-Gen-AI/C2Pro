"""Tenant/project-scoped reads and atomic replacement of one budget snapshot."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.budget_forecast.summary import (
    BudgetFormat,
    BudgetRole,
    BudgetSelectionRole,
    BudgetSnapshot,
    BudgetSourceExclusion,
    BudgetSourceRef,
    BudgetSourceSelection,
    SourceLine,
)

_PROJECT = text("SELECT id FROM public.projects WHERE id = :project_id AND tenant_id = :tenant_id")
_REVISION = text("""
    SELECT r.blob_key, r.blob_hash, COALESCE(upload.filename,
           CASE WHEN r.valid_to IS NULL AND d.file_hash = r.blob_hash THEN d.filename END) AS filename
      FROM public.document_revisions AS r
      JOIN public.documents AS d ON (d.id, d.project_id, d.tenant_id) = (r.document_id, r.project_id, r.tenant_id)
      LEFT JOIN LATERAL (
          SELECT e.payload ->> 'filename' AS filename
            FROM public.project_events e
           WHERE e.tenant_id = r.tenant_id AND e.project_id = r.project_id
             AND e.event_type = 'revision.ingested' AND e.source_revision_id = r.revision_id
             AND e.payload ->> 'document_id' = r.document_id::text
             AND e.payload ->> 'blob_hash' = r.blob_hash
             AND jsonb_typeof(e.payload -> 'filename') = 'string'
           ORDER BY e.created_at, e.event_id LIMIT 1
      ) AS upload ON true
     WHERE r.tenant_id = :tenant_id AND r.project_id = :project_id
       AND r.document_id = :document_id AND r.revision_id = :revision_id
       AND d.document_type = 'budget'
""")
_LOCK_PROJECT = text("""
    SELECT pg_advisory_xact_lock(hashtextextended(
        'budget_forecast:' || CAST(:tenant_id AS uuid)::text || ':' || CAST(:project_id AS uuid)::text, 0))
""")
_DELETE = text("""
    DELETE FROM public.budget_forecast_sources
    WHERE tenant_id = :tenant_id AND project_id = :project_id AND role = :role
""")
_INSERT_SOURCE = text("""
    INSERT INTO public.budget_forecast_sources
      (tenant_id, project_id, role, document_id, revision_id, filename, source_format, selected_by, exclusions)
    VALUES (:tenant_id, :project_id, :role, :document_id, :revision_id, :filename, :source_format, :selected_by, CAST(:exclusions AS jsonb))
""")
_INSERT_LINE = text("""
    INSERT INTO public.budget_forecast_lines
      (tenant_id, project_id, role, revision_id, item_code, description, amount, currency, sheet, cell, locator)
    VALUES (:tenant_id, :project_id, :role, :revision_id, :item_code, :description, :amount, :currency, :sheet, :cell, :locator)
""")
_READ = text("""
    SELECT s.role, s.document_id, s.revision_id, s.filename, s.source_format,
           CASE WHEN row_number() OVER (PARTITION BY s.role ORDER BY l.item_code) = 1
                THEN s.exclusions END AS exclusions,
           l.item_code, l.description, l.amount, l.currency, l.sheet, l.cell, l.locator
      FROM public.budget_forecast_sources s
      LEFT JOIN public.budget_forecast_lines l USING (tenant_id, project_id, role, revision_id)
     WHERE s.tenant_id = :tenant_id AND s.project_id = :project_id
       AND (CAST(:selected_by_cutoff AS timestamptz) IS NULL OR s.selected_at <= :selected_by_cutoff)
     ORDER BY s.role, l.item_code
""")


@dataclass(frozen=True, slots=True)
class RevisionInput:
    blob_key: str
    blob_hash: str
    filename: str | None


class BudgetForecastRepository:
    def __init__(self, session: AsyncSession, tenant_id: UUID, project_id: UUID) -> None:
        self.session = session
        self.scope = {"tenant_id": tenant_id, "project_id": project_id}

    async def project_exists(self) -> bool:
        return (await self.session.scalar(_PROJECT, self.scope)) is not None

    async def revision(self, selection: BudgetSourceSelection) -> RevisionInput | None:
        row = (
            (
                await self.session.execute(
                    _REVISION,
                    {
                        **self.scope,
                        "document_id": selection.document_id,
                        "revision_id": selection.revision_id,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        return RevisionInput(row["blob_key"], row["blob_hash"], row["filename"]) if row else None

    async def replace(self, role: BudgetSelectionRole, snapshot: BudgetSnapshot, actor: UUID) -> None:
        # Serialize updates to either role for this project; validation/parsing
        # has already succeeded, and transaction rollback restores prior rows.
        await self.session.execute(_LOCK_PROJECT, self.scope)
        args = {**self.scope, "role": role}
        await self.session.execute(_DELETE, args)
        source = snapshot.source
        await self.session.execute(
            _INSERT_SOURCE,
            {
                **args,
                "document_id": source.document_id,
                "revision_id": source.revision_id,
                "filename": source.file,
                "source_format": source.format,
                "selected_by": actor,
                "exclusions": json.dumps(
                    [item.model_dump(mode="json") for item in snapshot.exclusions]
                ),
            },
        )
        for offset in range(0, len(snapshot.lines), 250):
            await self.session.execute(
                _INSERT_LINE,
                [
                    {
                        **args,
                        "revision_id": source.revision_id,
                        "item_code": line.item_code,
                        "description": line.description,
                        "amount": line.amount,
                        "currency": line.currency,
                        "sheet": line.sheet,
                        "cell": line.cell,
                        "locator": line.locator,
                    }
                    for line in snapshot.lines[offset : offset + 250]
                ],
            )

    async def snapshots(
        self, *, selected_by_cutoff: datetime | None = None
    ) -> dict[BudgetRole, BudgetSnapshot]:
        snapshots: dict[BudgetRole, BudgetSnapshot] = {}
        # The entire summary input uses one MVCC statement, never a mixture of
        # one source before and one source after a concurrent update. Current
        # selections newer than the cutoff are withheld, not reconstructed.
        bindings = {**self.scope, "selected_by_cutoff": selected_by_cutoff}
        for row in (await self.session.execute(_READ, bindings)).mappings():
            # PROVISIONAL: el presupuesto de coste aprobado (`cost_baseline`) se guarda,
            # pero no entra en la comparación contratado/previsión.
            if row["role"] not in ("contracted", "forecast"):
                continue
            role = cast(BudgetRole, row["role"])
            if role not in snapshots:
                source = BudgetSourceRef(
                    document_id=row["document_id"],
                    revision_id=row["revision_id"],
                    file=row["filename"],
                    format=cast(BudgetFormat, row["source_format"]),
                )
                snapshots[role] = BudgetSnapshot(
                    source,
                    [],
                    [BudgetSourceExclusion.model_validate(item) for item in row["exclusions"]],
                )
            if row["item_code"] is None:
                continue
            snapshots[role].lines.append(
                SourceLine(
                    row["item_code"],
                    row["description"],
                    row["amount"],
                    row["currency"],
                    row["sheet"],
                    row["cell"],
                    row["locator"],
                )
            )
        return snapshots
