"""Siembra dos hallazgos pendientes para las capturas del estado 02 de la primera sesión.

EVIDENCIA, NO PRODUCTO. Con el adaptador sintético N4 el contrato deja un único hallazgo de
severidad alta y verificado; al aprobarlo no queda nada pendiente y la evaluación de coherencia del
triplete no levanta avisos, así que la guía nunca se detiene en «Paso 4 de 6». Para poder fotografiar
ese estado se siembran dos hallazgos pendientes (severidad CRITICA) sobre la revisión vigente del
contrato del proyecto de capturas.

Todo lo que inserta queda marcado en `alert_metadata` con `seeded_for_captures: true` y el motivo,
para que nadie lo confunda con una salida del modelo. En producción esos hallazgos los produce la IA
real sobre el contrato del cliente.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import asyncpg

FINDINGS = [
    {
        "rule_id": "CAPTURA-SEMBRADO-PLAZO",
        "control": "EPC-04",
        "title": "El plazo de ejecución del contrato no coincide con el del cronograma",
        "description": (
            "El contrato fija 12 meses desde la firma y el cronograma termina dos meses antes. "
            "Hallazgo sembrado para la captura del paso de revisión."
        ),
    },
    {
        "rule_id": "CAPTURA-SEMBRADO-IMPORTE",
        "control": "EPC-05",
        "title": "El importe del contrato supera el presupuesto disponible",
        "description": (
            "El importe contratado supera en un 8 % la partida presupuestaria equivalente. "
            "Hallazgo sembrado para la captura del paso de revisión."
        ),
    },
]


async def seed(project_id: str, document_id: str) -> int:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        raise SystemExit("falta DATABASE_URL")
    conn = await asyncpg.connect(dsn)
    try:
        revision = await conn.fetchrow(
            """
            SELECT revision_id, tenant_id
            FROM document_revisions
            WHERE document_id = $1::uuid
            ORDER BY rev_no DESC, created_at DESC
            LIMIT 1
            """,
            document_id,
        )
        if revision is None:
            raise SystemExit(f"el documento {document_id} no tiene ninguna revisión")
        revision_id = str(revision["revision_id"])
        tenant_id = str(revision["tenant_id"])
        inserted = 0
        for finding in FINDINGS:
            metadata = {
                # Claves que el contrato B1 exige para que el aviso cuente como hallazgo del
                # informe: sin `finding_type` o `epc_control_id` el aviso se descarta y la guía
                # no ve ninguna decisión pendiente (apps/web/lib/pilot-review/alert-contract.ts).
                "finding_type": "INCOHERENCIA",
                "epc_control_id": finding["control"],
                "severity_proposed": "critical",
                "document_revision_id": revision_id,
                "seeded_for_captures": True,
                "seeded_reason": (
                    "El adaptador sintético N4 no produce hallazgos pendientes tras aprobar el "
                    "contrato y la coherencia no levanta avisos; el estado 02 de la guía necesita "
                    "decisiones pendientes."
                ),
            }
            await conn.execute(
                """
                INSERT INTO alerts (
                    id, tenant_id, project_id, severity, alert_type, category, rule_id,
                    title, message, description, affected_entities, alert_metadata,
                    status, approval_status, created_at, updated_at
                )
                VALUES (
                    gen_random_uuid(), $1::uuid, $2::uuid, 'critical'::alertseverity, 'risk'::alerttype,
                    'coherencia', $3::text, $4::text, $4::text, $5::text, '{}'::jsonb, $6::jsonb,
                    'open'::alertstatus, 'PENDING'::approvalstatus, NOW(), NOW()
                )
                """,
                tenant_id,
                project_id,
                finding["rule_id"],
                finding["title"],
                finding["description"],
                json.dumps(metadata),
            )
            inserted += 1
        print(f"capturas: sembrados {inserted} hallazgos pendientes en el proyecto {project_id}")
        return inserted
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--document-id", required=True)
    args = parser.parse_args()
    asyncio.run(seed(args.project_id, args.document_id))


if __name__ == "__main__":
    sys.exit(main())
