"""One SQL projection for the purchasing plan and later Excel export."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_CURRENT_WBS = """
WITH current_wbs AS (
                SELECT id, baseline_no FROM wbs_baselines WHERE tenant_id=:tenant AND project_id=:project
                ORDER BY baseline_no DESC LIMIT 1
            )
"""
_PACKAGE_ROWS = """
SELECT p.id, p.reference, p.name, p.incoterm_code, p.incoterm_place,
                   p.wbs_node_id, n.code AS wbs_code, n.name AS wbs_name, b.id AS baseline_id, b.baseline_no,
                   COALESCE(c.items, '[]'::jsonb) AS components, COALESCE(h.items, '[]'::jsonb) AS wbs_history,
                   COALESCE(e.items, '[]'::jsonb) AS status_history
            FROM procurement_packages p
            CROSS JOIN current_wbs b
            JOIN wbs_baseline_nodes n ON n.baseline_id=b.id AND n.node_id=p.wbs_node_id
                AND n.project_id=p.project_id AND n.tenant_id=p.tenant_id
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('id', c.id, 'reference', c.reference, 'name', c.name,
                    'strategy', c.strategy) ORDER BY c.reference, c.id) AS items
                FROM procurement_package_components c
                WHERE c.tenant_id=p.tenant_id AND c.project_id=p.project_id AND c.package_id=p.id
            ) c ON true
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('link_revision', h.link_revision, 'baseline_id', h.baseline_id,
                    'node_id', h.wbs_node_id, 'linked_at', h.linked_at) ORDER BY h.link_revision) AS items
                FROM procurement_package_wbs_history h
                WHERE h.tenant_id=p.tenant_id AND h.project_id=p.project_id AND h.package_id=p.id
            ) h ON true
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('id', e.id, 'status', e.status, 'effective_on', e.effective_on,
                    'recorded_at', e.recorded_at, 'actor_id', e.actor_id)
                    ORDER BY e.effective_on DESC, e.recorded_at DESC, e.id DESC) AS items
                FROM procurement_package_status_history e
                WHERE e.tenant_id=p.tenant_id AND e.project_id=p.project_id AND e.package_id=p.id
                    AND (CAST(:as_of AS date) IS NULL OR (
                        e.effective_on <= CAST(:as_of AS date)
                        AND e.recorded_at < ((CAST(:as_of AS date) + 1)::timestamp AT TIME ZONE 'UTC')
                    ))
            ) e ON true
            WHERE p.tenant_id=:tenant AND p.project_id=:project
                AND (CAST(:package AS uuid) IS NULL OR p.id=:package)
"""
_TREE_AND_PACKAGES = text(f"""
    {_CURRENT_WBS}, package_rows AS ({_PACKAGE_ROWS})
    SELECT COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.reference, p.id) FROM package_rows p),
                    '[]'::jsonb) AS packages,
           COALESCE((SELECT jsonb_agg(jsonb_build_object(
                    'node_id', n.node_id, 'parent_id', n.parent_id, 'code', n.code,
                    'name', n.name, 'sort_order', n.sort_order
                ) ORDER BY n.sort_order, n.node_id)
                FROM wbs_baseline_nodes n JOIN current_wbs b ON b.id=n.baseline_id
                WHERE n.tenant_id=:tenant AND n.project_id=:project), '[]'::jsonb) AS nodes
""")
_READ_PACKAGES = text(f"{_CURRENT_WBS} {_PACKAGE_ROWS} ORDER BY p.reference, p.id")


class PackagePlanRepository:
    def __init__(self, db: AsyncSession, tenant_id: UUID, project_id: UUID) -> None:
        self.db = db
        self.scope = {"tenant": tenant_id, "project": project_id}

    async def project_exists(self) -> bool:
        return bool(await self.db.scalar(text(
            "SELECT EXISTS(SELECT 1 FROM projects WHERE id = :project AND tenant_id = :tenant)"
        ), self.scope))

    async def read(self, package_id: UUID | None = None) -> list[dict[str, Any]]:
        # One statement so package, components, history and baseline are from the same snapshot.
        result = await self.db.execute(_READ_PACKAGES, {**self.scope, "package": package_id, "as_of": None})
        return [dict(row) for row in result.mappings()]

    async def read_plan_snapshot(self, *, as_of: date) -> dict[str, Any]:
        result = await self.db.execute(_TREE_AND_PACKAGES, {**self.scope, "package": None, "as_of": as_of})
        return dict(result.mappings().one())

    async def create(self, package_id: UUID, values: dict[str, Any], components: list[dict[str, Any]]) -> None:
        await self.db.execute(text("""
            INSERT INTO procurement_packages (id, tenant_id, project_id, reference, name, wbs_node_id,
                                              incoterm_code, incoterm_place)
            VALUES (:package, :tenant, :project, :reference, :name, :wbs_node_id, :incoterm_code, :incoterm_place)
        """), {**self.scope, **values, "package": package_id})
        if components:
            await self.db.execute(text("""
                INSERT INTO procurement_package_components (id, tenant_id, project_id, package_id, reference, name, strategy)
                VALUES (:id, :tenant, :project, :package, :reference, :name, :strategy)
            """), [{**self.scope, **item, "package": package_id} for item in components])

    async def reassign(
        self, package_id: UUID, *, expected_node_id: UUID, expected_baseline_id: UUID, new_node_id: UUID,
    ) -> bool:
        await self.db.execute(text(
            "SELECT id FROM projects WHERE tenant_id=:tenant AND id=:project FOR KEY SHARE"
        ), self.scope)
        changed = await self.db.scalar(text("""
            UPDATE procurement_packages SET wbs_node_id = :target
            WHERE id=:package AND tenant_id=:tenant AND project_id=:project AND wbs_node_id=:expected
              AND :baseline = (
                  SELECT id FROM wbs_baselines WHERE tenant_id=:tenant AND project_id=:project
                  ORDER BY baseline_no DESC LIMIT 1
              )
            RETURNING id
        """), {**self.scope, "package": package_id, "target": new_node_id,
               "expected": expected_node_id, "baseline": expected_baseline_id})
        return changed is not None

    async def record_status(
        self, package_id: UUID, *, event_id: UUID, actor_id: UUID, status: str, effective_on: date,
    ) -> dict[str, Any] | None:
        result = await self.db.execute(text("""
            INSERT INTO procurement_package_status_history (id, tenant_id, project_id, package_id, status,
                                                            effective_on, actor_id)
            SELECT :event, p.tenant_id, p.project_id, p.id, :status, :effective_on, :actor
            FROM procurement_packages p WHERE p.id=:package AND p.tenant_id=:tenant AND p.project_id=:project
            RETURNING id, status, effective_on, recorded_at, actor_id
        """), {**self.scope, "event": event_id, "package": package_id, "status": status,
               "effective_on": effective_on, "actor": actor_id})
        row = result.mappings().one_or_none()
        return dict(row) if row is not None else None
