"""Fixture del plan de compras con importes, para las capturas del carril E2E (CI).

Por qué se siembra y no se ejercita: aprobar una WBS exige que quien aprueba sea distinto de
quien envía (`WBS_GOVERNANCE_FORBIDDEN`, separación de funciones) y el carril E2E tiene una
sola identidad. Así que la baseline aprobada que la pantalla necesita se carga **fuera de
banda**, como ya hace el soporte de pruebas del repositorio (`tests/support/legacy_wbs.py`):
triggers y claves foráneas apagados mientras dura la carga, dentro de la transacción de quien
llama.

Lo que eso significa para la captura: el proyecto, los paquetes y sus importes son filas que el
producto pinta como cualquier otra, pero **la aprobación de la WBS no se ejerció en CI**: está
sembrada, y el cambio se declara a sí mismo como auto-aprobado porque eso es lo que es. Nada de
esto es dato de producción: identificadores fijos, tenant sintético y tres importes inventados.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.projects.adapters.persistence.models import ProjectORM
from tests.e2e_seed.seed_wedge import TENANT_ID, USER_ID
from tests.support.legacy_wbs import legacy_wbs_writes

PROJECT_ID = UUID("00000000-0000-0000-0000-00000000c311")
CHANGE_SET_ID = UUID("00000000-0000-0000-0000-00000000c312")
BASELINE_ID = UUID("00000000-0000-0000-0000-00000000c313")

ROOT_NODE_ID = UUID("00000000-0000-0000-0000-00000000c321")
ELECTRICAL_NODE_ID = UUID("00000000-0000-0000-0000-00000000c322")
COOLING_NODE_ID = UUID("00000000-0000-0000-0000-00000000c323")

PACKAGE_IDS = (
    UUID("00000000-0000-0000-0000-00000000c331"),
    UUID("00000000-0000-0000-0000-00000000c332"),
    UUID("00000000-0000-0000-0000-00000000c333"),
)

CURRENCY = "EUR"

# (id, code, name, parent, sort_order, lft, rgt, depth)
_NODES = (
    (ROOT_NODE_ID, "1", "Estructura e instalaciones", None, 1, 1, 6, 0),
    (ELECTRICAL_NODE_ID, "1.1", "Instalacion electrica", ROOT_NODE_ID, 1, 2, 3, 1),
    (COOLING_NODE_ID, "1.2", "Climatizacion", ROOT_NODE_ID, 2, 4, 5, 1),
)

# (id, reference, name, node, amount)
_PACKAGES = (
    (PACKAGE_IDS[0], "PC-001", "Cuadro general de baja tension", ELECTRICAL_NODE_ID, "84500.00"),
    (PACKAGE_IDS[1], "PC-002", "Cableado y bandejas", ELECTRICAL_NODE_ID, "31250.50"),
    (PACKAGE_IDS[2], "PC-003", "Enfriadora y conductos", COOLING_NODE_ID, "127900.00"),
)

_DIGEST = "sha256:" + "0" * 64


async def _upsert_project(db: AsyncSession) -> None:
    if await db.get(ProjectORM, PROJECT_ID) is not None:
        return
    db.add(
        ProjectORM(
            id=PROJECT_ID,
            tenant_id=TENANT_ID,
            name="Plan de compras E2E",
            code="E2E-PLAN-COMPRAS",
            status="active",
            project_type="construction",
            description="Datos sinteticos para las capturas del plan de compras (CI)",
            currency=CURRENCY,
        )
    )
    await db.flush()


async def seed_procurement_plan_costs(db: AsyncSession) -> None:
    """Idempotente: proyecto + WBS aprobada sembrada + tres paquetes con importe comprado."""
    await _upsert_project(db)

    already = await db.scalar(
        text("SELECT 1 FROM wbs_baselines WHERE tenant_id = :t AND project_id = :p"),
        {"t": TENANT_ID, "p": PROJECT_ID},
    )
    if already:
        return

    now = datetime.now(UTC)
    # wbs_nodes.created_at/updated_at son TIMESTAMP SIN zona; el resto, timestamptz.
    now_naive = now.replace(tzinfo=None)
    scope = {"t": TENANT_ID, "p": PROJECT_ID, "u": USER_ID}

    async with legacy_wbs_writes(db):
        # El cambio que "produjo" la baseline: APPLIED y auto-aprobado, que es lo que es.
        await db.execute(
            text(
                "INSERT INTO wbs_change_sets (id, tenant_id, project_id, origin, entry_mode, status, revision, "
                "title, created_by, created_by_kind, submitted_revision, submitted_digest, submitted_by, submitted_at, "
                "decided_by, decided_at, decided_self_approval, closed_at) VALUES "
                "(:cs, :t, :p, 'manual', 'GENERATE', 'APPLIED', 1, :title, :u, 'human', 1, :digest, :u, :now, "
                ":u, :now, true, :now)"
            ),
            {
                **scope,
                "cs": CHANGE_SET_ID,
                "title": "WBS sintetica del plan de compras (fixture de CI)",
                "digest": _DIGEST,
                "now": now,
            },
        )
        await db.execute(
            text(
                "INSERT INTO wbs_baselines (id, tenant_id, project_id, baseline_no, source_change_set_id, "
                "tree_digest, change_set_digest, node_count, approved_by, approved_by_kind, self_approved) VALUES "
                "(:bl, :t, :p, 1, :cs, :digest, :digest, :count, :u, 'human', true)"
            ),
            {**scope, "bl": BASELINE_ID, "cs": CHANGE_SET_ID, "digest": _DIGEST, "count": len(_NODES)},
        )

        for node_id, code, name, parent, position, lft, rgt, depth in _NODES:
            await db.execute(
                text(
                    "INSERT INTO wbs_nodes (id, tenant_id, project_id, parent_id, sort_order, code, name, "
                    "lft, rgt, depth, created_at, updated_at) VALUES "
                    "(:id, :t, :p, :parent, :position, :code, :name, :lft, :rgt, :depth, :now, :now)"
                ),
                {
                    **scope,
                    "id": node_id,
                    "parent": parent,
                    "position": position,
                    "code": code,
                    "name": name,
                    "lft": lft,
                    "rgt": rgt,
                    "depth": depth,
                    "now": now_naive,
                },
            )
            await db.execute(
                text(
                    "INSERT INTO wbs_baseline_nodes (baseline_id, node_id, tenant_id, project_id, parent_id, "
                    "sort_order, code, name) VALUES (:bl, :id, :t, :p, :parent, :position, :code, :name)"
                ),
                {
                    **scope,
                    "bl": BASELINE_ID,
                    "id": node_id,
                    "parent": parent,
                    "position": position,
                    "code": code,
                    "name": name,
                },
            )

        for package_id, reference, name, node_id, amount in _PACKAGES:
            await db.execute(
                text(
                    "INSERT INTO procurement_packages (id, tenant_id, project_id, reference, name, wbs_node_id, "
                    "linked_baseline_id, link_revision, amount, amount_currency) VALUES "
                    "(:id, :t, :p, :reference, :name, :node, :bl, 1, :amount, :currency)"
                ),
                {
                    **scope,
                    "id": package_id,
                    "reference": reference,
                    "name": name,
                    "node": node_id,
                    "bl": BASELINE_ID,
                    "amount": amount,
                    "currency": CURRENCY,
                },
            )
            await db.execute(
                text(
                    "INSERT INTO procurement_package_wbs_history (tenant_id, project_id, package_id, link_revision, "
                    "baseline_id, wbs_node_id) VALUES (:t, :p, :id, 1, :bl, :node)"
                ),
                {**scope, "id": package_id, "bl": BASELINE_ID, "node": node_id},
            )


__all__ = [
    "BASELINE_ID",
    "CHANGE_SET_ID",
    "COOLING_NODE_ID",
    "CURRENCY",
    "ELECTRICAL_NODE_ID",
    "PACKAGE_IDS",
    "PROJECT_ID",
    "ROOT_NODE_ID",
    "seed_procurement_plan_costs",
]
