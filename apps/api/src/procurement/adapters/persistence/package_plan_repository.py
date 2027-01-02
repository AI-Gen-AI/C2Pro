"""One SQL projection for the purchasing plan and later Excel export."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.procurement.domain.package_cost_summary import to_cents

_CURRENT_WBS = """
WITH current_wbs AS (
                SELECT id, baseline_no FROM wbs_baselines WHERE tenant_id=:tenant AND project_id=:project
                ORDER BY baseline_no DESC LIMIT 1
            )
"""
_TIMING_CONFIRMATION_CURRENT = """\
                   (p.timing_confirmed_at IS NOT NULL AND p.need_activity_link_event_id IS NOT NULL
                    AND EXISTS (SELECT 1 FROM project_events le
                                 WHERE le.event_id = p.need_activity_link_event_id
                                   AND le.tenant_id = p.tenant_id AND le.project_id = p.project_id
                                   AND (le.payload->>'wbs_node_id')::uuid = p.wbs_node_id
                                   AND (le.payload->>'wbs_baseline_id')::uuid = b.id
                                   -- Y el cronograma que respalda el vínculo tiene que seguir
                                   -- siendo el aprobado vigente: si se aprueba otra revisión,
                                   -- la confirmación caduca aunque el nodo y la WBS no cambien.
                                   AND le.source_revision_id = (
                                       SELECT a.document_revision_id
                                         FROM public.document_artifacts a
                                         JOIN public.document_revisions v
                                           ON (v.revision_id, v.document_id, v.project_id, v.tenant_id) =
                                              (a.document_revision_id, a.document_id, a.project_id, a.tenant_id)
                                         JOIN public.project_events e
                                           ON e.tenant_id = a.tenant_id AND e.project_id = a.project_id
                                          AND e.source_revision_id = v.revision_id
                                          AND e.event_type = 'structured_source.trust_decided'
                                          AND e.payload->>'decision' = 'APPROVE'
                                          AND e.payload->>'source_assessment' = 'HEALTH_USE_APPROVED'
                                          AND e.payload->>'authority' = 'EXPLICIT_HUMAN_STRUCTURED_SOURCE_TRUST'
                                          AND e.actor = 'user:' || (e.payload->>'decided_by')
                                          AND e.payload->>'artifact_id' = a.artifact_id::text
                                          AND e.payload->>'artifact_version' = a.artifact_version::text
                                          AND e.payload->>'artifact_hash' = a.artifact_hash
                                          AND e.payload->'health_use' = a.payload->'structured_source'->'health_use'
                                         JOIN public.review_items r
                                           ON r.id::text = e.payload->>'review_row_id'
                                          AND r.tenant_id = a.tenant_id AND r.project_id = a.project_id
                                          AND r.document_id = a.document_id
                                          AND r.review_metadata->'candidate_binding'->>'artifact_id' = a.artifact_id::text
                                          AND r.review_metadata->'structured_trust_decision'->>'event_id' = e.event_id::text
                                        WHERE a.tenant_id = p.tenant_id AND a.project_id = p.project_id
                                          -- Del mismo documento que el vínculo: otro cronograma
                                          -- aprobado del proyecto no caduca esta confirmación.
                                          AND a.document_id = (le.payload->>'source_document_id')::uuid
                                          AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
                                          AND v.blob_hash = a.payload->'structured_source'->>'blob_sha256'
                                          AND a.payload->'structured_source'->>'family' = 'schedule'
                                        ORDER BY e.occurred_at DESC LIMIT 1)))
"""

_PACKAGE_ROWS = """
SELECT p.id, p.reference, p.name, p.incoterm_code, p.incoterm_place,
                   p.wbs_node_id, n.code AS wbs_code, n.name AS wbs_name, b.id AS baseline_id, b.baseline_no,
                   p.required_on_site, p.timing_confirmed_at, p.timing_confirmed_by,
                   p.route_order_evidence_origin, p.route_order_evidence_ref,
                   -- La confirmación solo vale mientras el vínculo que la sostiene siga siendo
                   -- el de este nodo y esta línea base: si el cronograma se re-aprueba o el
                   -- paquete cambia de nodo, la fecha antigua deja de darse por buena.
                   __TIMING_CONFIRMATION_CURRENT__
                       AS timing_confirmation_current,
                   -- El plazo no se suma aquí: se calcula con el orden guardado de las etapas.
                   (SELECT jsonb_agg(jsonb_build_object(
                        'stage', s.stage, 'calendar_days', s.calendar_days,
                        'evidence_origin', s.evidence_origin, 'evidence_ref', s.evidence_ref,
                        'predecessors', s.predecessors) ORDER BY s.stage)
                      FROM procurement_package_route_steps s
                     WHERE s.tenant_id=p.tenant_id AND s.project_id=p.project_id AND s.package_id=p.id)
                       AS route_steps,
                   -- Ciclo de compra de D4: override del paquete y, si no, el del proyecto.
                   COALESCE(p.purchase_cycle_days,
                            (SELECT pr.purchase_cycle_days FROM public.projects pr
                              WHERE pr.tenant_id=p.tenant_id AND pr.id=p.project_id), 15)
                       AS purchase_cycle_days,
                    p.critical,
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
_COST_ROWS_QUERY = """
SELECT p.id AS package_id, p.amount::text AS package_amount, p.amount_currency AS package_currency,
       l.role, l.item_code, f.amount::text AS line_amount, parent.item_code AS parent_item_code,
       f.currency AS line_currency
FROM procurement_packages p
LEFT JOIN procurement_package_budget_lines l
       ON l.tenant_id = p.tenant_id AND l.project_id = p.project_id AND l.package_id = p.id
LEFT JOIN procurement_package_budget_lines parent
       ON parent.tenant_id = l.tenant_id AND parent.project_id = l.project_id
      AND parent.package_id = l.package_id AND parent.id = l.parent_budget_line_id
LEFT JOIN budget_forecast_lines f
       ON f.tenant_id = l.tenant_id AND f.project_id = l.project_id
      AND f.role = l.role AND f.item_code = l.item_code
WHERE p.tenant_id = :tenant AND p.project_id = :project
  AND (CAST(:package AS uuid) IS NULL OR p.id = :package)
"""
_TREE_AND_PACKAGES = text(f"""
    {_CURRENT_WBS}, package_rows AS ({_PACKAGE_ROWS}), cost_rows AS ({_COST_ROWS_QUERY})
    SELECT COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.reference, p.id) FROM package_rows p),
                    '[]'::jsonb) AS packages,
           COALESCE((SELECT jsonb_agg(jsonb_build_object(
                    'node_id', n.node_id, 'parent_id', n.parent_id, 'code', n.code,
                    'name', n.name, 'sort_order', n.sort_order
                ) ORDER BY n.sort_order, n.node_id)
                FROM wbs_baseline_nodes n JOIN current_wbs b ON b.id=n.baseline_id
                WHERE n.tenant_id=:tenant AND n.project_id=:project), '[]'::jsonb) AS nodes,
           COALESCE((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.package_id, c.role, c.item_code)
                FROM cost_rows c), '[]'::jsonb) AS costs
""")
_READ_PACKAGES = text(f"{_CURRENT_WBS} {_PACKAGE_ROWS} ORDER BY p.reference, p.id")

_COST_ROWS = text(f"{_COST_ROWS_QUERY} ORDER BY p.id, l.role, l.item_code")


def _decimal(value: Any) -> Decimal | None:
    """A money value as Decimal from either driver shape: numeric or the text of the jsonb."""

    return None if value is None else Decimal(str(value))


def _cents(value: Any) -> Decimal:
    """Un importe de la base en céntimos: numeric(24,6) guarda seis y aquí salen dos."""

    return to_cents(Decimal(str(value)))


def _cost_map(rows: Iterable[Mapping[Any, Any]]) -> dict[UUID, dict[str, Any]]:
    """The package -> {amount, currency, rows} map, from the SQL rows or from the plan jsonb."""

    costs: dict[UUID, dict[str, Any]] = {}
    for row in rows:
        entry = costs.setdefault(
            UUID(str(row["package_id"])),
            {"amount": _decimal(row["package_amount"]), "currency": row["package_currency"], "rows": []},
        )
        if row["role"] is not None:
            entry["rows"].append(
                (
                    row["role"], row["item_code"], _decimal(row["line_amount"]),
                    row["parent_item_code"], row["line_currency"],
                )
            )
    return costs


_CONTRACTED_PARTS = text("""
SELECT item_code, description, amount, currency
FROM budget_forecast_lines
WHERE tenant_id = :tenant AND project_id = :project AND role = 'contracted'
ORDER BY item_code
""")


_TIMING_ROW = """
WITH current_wbs AS (
    SELECT id, baseline_no FROM wbs_baselines WHERE tenant_id=:tenant AND project_id=:project
    ORDER BY baseline_no DESC LIMIT 1
)
SELECT p.id, p.wbs_node_id, b.id AS baseline_id, p.required_on_site,
       p.need_activity_key, p.need_activity_locator, p.need_activity_link_event_id,
       p.route_order_evidence_origin, p.route_order_evidence_ref,
       p.timing_confirmed_at, p.timing_confirmed_by, p.timing_version,
       __TIMING_CONFIRMATION_CURRENT__ AS timing_confirmation_current,
       COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'stage', s.stage, 'calendar_days', s.calendar_days,
            'evidence_origin', s.evidence_origin, 'evidence_ref', s.evidence_ref,
            'predecessors', s.predecessors) ORDER BY s.stage)
           FROM procurement_package_route_steps s
          WHERE s.tenant_id=p.tenant_id AND s.project_id=p.project_id AND s.package_id=p.id),
        '[]'::jsonb) AS route_steps
FROM procurement_packages p
CROSS JOIN current_wbs b
WHERE p.id=:package AND p.tenant_id=:tenant AND p.project_id=:project
"""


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

    async def read_contracted_parts(self) -> list[dict[str, Any]]:
        """Partidas contratadas del proyecto: la lista de la que cuelga cada línea de coste."""

        result = await self.db.execute(_CONTRACTED_PARTS, self.scope)
        return [
            {
                "item_code": row["item_code"],
                "description": row["description"],
                # Dos decimales, como el resto de importes del plan: la base guarda seis.
                "amount": _cents(row["amount"]),
                "currency": row["currency"],
            }
            for row in result.mappings()
        ]

    async def read_plan_snapshot(self, *, as_of: date) -> dict[str, Any]:
        """Packages, approved WBS and amounts, read by one statement.

        A single statement sees a single snapshot, so a write committed while the plan is
        being read cannot leave the package side and the money side in different states.
        """

        result = await self.db.execute(_TREE_AND_PACKAGES, {**self.scope, "package": None, "as_of": as_of})
        snapshot = dict(result.mappings().one())
        snapshot["costs"] = _cost_map(snapshot["costs"])
        return snapshot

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

    # --- Plazo del paquete: escritura y confirmación (ADR-037 D3/D4, #1620) -------------

    async def read_timing(self, package_id: UUID) -> dict[str, Any] | None:
        """El plazo guardado tal cual, con sus etapas y su versión, o None si no hay paquete."""

        result = await self.db.execute(text(_TIMING_ROW), {**self.scope, "package": package_id})
        row = result.mappings().one_or_none()
        return dict(row) if row is not None else None

    async def save_timing(
        self, package_id: UUID, *, expected_version: int, values: Mapping[str, Any],
        steps: Sequence[Mapping[str, Any]], actor_id: UUID,
        confirmed_at: datetime | None = None, confirmed_by: UUID | None = None,
    ) -> bool:
        """Guarda una revisión del plazo. False si la versión cambió desde que se leyó.

        La cabecera se actualiza en una sola sentencia con la versión esperada en el WHERE:
        si otra edición se adelantó, no se toca ninguna fila y el llamante responde 409. Las
        etapas se reemplazan en la misma transacción, así que nunca hay cabecera y etapas de
        revisiones distintas.
        """

        await self.db.execute(text(
            "SELECT id FROM projects WHERE tenant_id=:tenant AND id=:project FOR KEY SHARE"
        ), self.scope)
        changed = await self.db.scalar(text("""
            UPDATE procurement_packages
               SET required_on_site = :required_on_site,
                   need_activity_key = :need_activity_key,
                   need_activity_locator = :need_activity_locator,
                   need_activity_link_event_id = :need_activity_link_event_id,
                   route_order_evidence_origin = :order_origin,
                   route_order_evidence_ref = :order_ref,
                   timing_confirmed_at = :confirmed_at,
                   timing_confirmed_by = :confirmed_by,
                   timing_version = :new_version
             WHERE id = :package AND tenant_id = :tenant AND project_id = :project
               AND timing_version = :expected_version
            RETURNING id
        """), {**self.scope, "package": package_id, "expected_version": expected_version,
               "new_version": expected_version + 1, **values,
               "confirmed_at": confirmed_at, "confirmed_by": confirmed_by})
        if changed is None:
            return False
        await self.db.execute(text("""
            DELETE FROM procurement_package_route_steps
            WHERE tenant_id=:tenant AND project_id=:project AND package_id=:package
        """), {**self.scope, "package": package_id})
        if steps:
            await self.db.execute(text("""
                INSERT INTO procurement_package_route_steps
                    (id, tenant_id, project_id, package_id, stage, calendar_days,
                     evidence_origin, evidence_ref, predecessors, recorded_by)
                VALUES (:id, :tenant, :project, :package, :stage, :calendar_days,
                        :evidence_origin, :evidence_ref, :predecessors, :recorded_by)
            """), [{**self.scope, "package": package_id, "recorded_by": actor_id, **step} for step in steps])
        return True

    # --- Approved cost baseline and purchased amount (C2 entrega 2b) -------------------

    async def read_cost_rows(self, package_id: UUID | None = None) -> dict[UUID, dict[str, Any]]:
        result = await self.db.execute(_COST_ROWS, {**self.scope, "package": package_id})
        return _cost_map(result.mappings())

    async def set_amount(
        self, package_id: UUID, *, amount: Any, currency: str
    ) -> dict[str, Any] | None:
        result = await self.db.execute(text("""
            UPDATE procurement_packages SET amount = :amount, amount_currency = :currency
            WHERE id = :package AND tenant_id = :tenant AND project_id = :project
            RETURNING amount, amount_currency
        """), {**self.scope, "package": package_id, "amount": amount, "currency": currency})
        row = result.mappings().one_or_none()
        return dict(row) if row is not None else None

    async def set_critical(self, package_id: UUID, *, critical: bool) -> bool:
        """Marca a mano la criticidad del paquete: no se deriva del camino crítico."""

        changed = await self.db.scalar(text("""
            UPDATE procurement_packages SET critical = :critical
            WHERE id = :package AND tenant_id = :tenant AND project_id = :project
            RETURNING id
        """), {**self.scope, "package": package_id, "critical": critical})
        return changed is not None

    async def link_cost_line(
        self, package_id: UUID, *, item_code: str, parent_item_code: str | None, actor_id: UUID,
    ) -> str:
        """Link an approved cost_baseline line to its contracted part.

        Returns "linked", "already_linked", "unknown_line" (no approved cost_baseline line
        carries that code) or "parent_not_contracted" (the part is not in this package's
        contracted lines, so the cost would hang from nothing).
        """

        if parent_item_code is not None and not await self.db.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM procurement_package_budget_lines l
                WHERE l.tenant_id = :tenant AND l.project_id = :project AND l.package_id = :package
                  AND l.role = 'contracted' AND l.item_code = :parent
            )
        """), {**self.scope, "package": package_id, "parent": parent_item_code}):
            return "parent_not_contracted"
        linked = await self.db.scalar(text("""
            INSERT INTO procurement_package_budget_lines
                (id, tenant_id, project_id, package_id, role, item_code, parent_budget_line_id, created_by)
            SELECT :id, l.tenant_id, l.project_id, :package, 'cost_baseline', l.item_code, parent.id, :actor
            FROM budget_forecast_lines l
            LEFT JOIN procurement_package_budget_lines parent
                   ON parent.tenant_id = l.tenant_id AND parent.project_id = l.project_id
                  AND parent.package_id = :package AND parent.role = 'contracted'
                  AND parent.item_code = :parent
            WHERE l.tenant_id = :tenant AND l.project_id = :project
              AND l.role = 'cost_baseline' AND l.item_code = :code
            ON CONFLICT (tenant_id, project_id, package_id, role, item_code) DO NOTHING
            RETURNING id
        """), {**self.scope, "package": package_id, "id": uuid4(), "actor": actor_id,
               "code": item_code, "parent": parent_item_code})
        if linked is not None:
            return "linked"
        known = await self.db.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM budget_forecast_lines l
                WHERE l.tenant_id = :tenant AND l.project_id = :project
                  AND l.role = 'cost_baseline' AND l.item_code = :code
            )
        """), {**self.scope, "code": item_code})
        return "already_linked" if known else "unknown_line"

    async def read_package_contracted_parts(self, package_id: UUID) -> list[dict[str, Any]]:
        """Partidas contratadas de este paquete, con lo que hace falta para elegirlas."""

        result = await self.db.execute(text("""
            SELECT l.item_code, f.description, f.amount, f.currency
            FROM procurement_package_budget_lines l
            JOIN budget_forecast_lines f
              ON f.tenant_id = l.tenant_id AND f.project_id = l.project_id
             AND f.role = 'contracted' AND f.item_code = l.item_code
            WHERE l.tenant_id = :tenant AND l.project_id = :project AND l.package_id = :package
              AND l.role = 'contracted'
            ORDER BY l.item_code
        """), {**self.scope, "package": package_id})
        return [
            {
                "item_code": row["item_code"],
                "description": row["description"],
                "amount": _cents(row["amount"]),
                "currency": row["currency"],
            }
            for row in result.mappings()
        ]

    async def link_contracted_part(self, package_id: UUID, *, item_code: str, actor_id: UUID) -> str:
        """Cuelga una partida contratada del proyecto de este paquete.

        Returns "linked", "already_linked" or "unknown_part" (el proyecto no tiene esa partida
        contratada, así que el paquete no puede colgar de ella).
        """

        if not await self.db.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM budget_forecast_lines
                WHERE tenant_id = :tenant AND project_id = :project
                  AND role = 'contracted' AND item_code = :code
            )
        """), {**self.scope, "code": item_code}):
            return "unknown_part"
        linked = await self.db.scalar(text("""
            INSERT INTO procurement_package_budget_lines
                (id, tenant_id, project_id, package_id, role, item_code, created_by)
            VALUES (:id, :tenant, :project, :package, 'contracted', :code, :actor)
            ON CONFLICT (tenant_id, project_id, package_id, role, item_code) DO NOTHING
            RETURNING id
        """), {**self.scope, "package": package_id, "code": item_code, "actor": actor_id, "id": uuid4()})
        return "linked" if linked is not None else "already_linked"

    async def unlink_contracted_part(self, package_id: UUID, item_code: str) -> str:
        """Quita la partida del paquete si no le cuelga ninguna línea de coste.

        Returns "removed", "not_linked" or "has_cost_lines": una línea de coste sin su partida
        se quedaría colgando de nada, así que primero se desenlazan sus líneas.
        """

        if await self.db.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM procurement_package_budget_lines child
                JOIN procurement_package_budget_lines parent
                  ON parent.tenant_id = child.tenant_id AND parent.project_id = child.project_id
                 AND parent.package_id = child.package_id AND parent.id = child.parent_budget_line_id
                WHERE child.tenant_id = :tenant AND child.project_id = :project
                  AND child.package_id = :package AND child.role = 'cost_baseline'
                  AND parent.role = 'contracted' AND parent.item_code = :code
            )
        """), {**self.scope, "package": package_id, "code": item_code}):
            return "has_cost_lines"
        removed = await self.db.scalar(text("""
            DELETE FROM procurement_package_budget_lines
            WHERE tenant_id = :tenant AND project_id = :project AND package_id = :package
              AND role = 'contracted' AND item_code = :code
            RETURNING id
        """), {**self.scope, "package": package_id, "code": item_code})
        return "removed" if removed is not None else "not_linked"

    async def unlink_cost_line(self, package_id: UUID, item_code: str) -> bool:
        removed = await self.db.scalar(text("""
            DELETE FROM procurement_package_budget_lines
            WHERE tenant_id = :tenant AND project_id = :project AND package_id = :package
              AND role = 'cost_baseline' AND item_code = :code
            RETURNING id
        """), {**self.scope, "package": package_id, "code": item_code})
        return removed is not None

_PACKAGE_ROWS = _PACKAGE_ROWS.replace("__TIMING_CONFIRMATION_CURRENT__", _TIMING_CONFIRMATION_CURRENT)
_TIMING_ROW = _TIMING_ROW.replace("__TIMING_CONFIRMATION_CURRENT__", _TIMING_CONFIRMATION_CURRENT)
