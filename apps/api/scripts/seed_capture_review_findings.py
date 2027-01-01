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


def _as_dict(value: object) -> dict:
    """asyncpg devuelve las columnas jsonb como texto: hay que parsearlas."""
    if isinstance(value, str):
        return json.loads(value)
    return dict(value or {})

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
        # Plantilla: un aviso REAL del informe B1 de este proyecto. Copiar su forma garantiza que
        # el mapeo del producto (alert_type, category, alert_metadata…) lo reconozca como hallazgo;
        # inventar columnas a mano fue lo que hizo que la guía no los contara.
        template = await conn.fetchrow(
            """
            SELECT *
            FROM alerts
            WHERE project_id = $1::uuid AND alert_metadata ? 'finding_type'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            project_id,
        )
        if template is None:
            # Sin aviso B1 todavía: vale cualquier aviso del proyecto como plantilla de forma.
            template = await conn.fetchrow(
                """
                SELECT *
                FROM alerts
                WHERE project_id = $1::uuid
                ORDER BY created_at DESC
                LIMIT 1
                """,
                project_id,
            )
        if template is None:
            raise SystemExit(
                "no hay ningún aviso B1 del que copiar la forma: sube y analiza los documentos primero"
            )
        for index, finding in enumerate(FINDINGS, start=1):
            metadata = _as_dict(template["alert_metadata"])
            metadata["seeded_for_captures"] = True
            metadata["seeded_reason"] = (
                "El adaptador sintético N4 no deja hallazgos pendientes tras aprobar el contrato y "
                "la coherencia no siempre levanta avisos; el estado 02 de la guía necesita "
                "decisiones pendientes. Copia de un aviso real del propio proyecto."
            )
            metadata["document_revision_id"] = revision_id
            await conn.execute(
                """
                INSERT INTO alerts (
                    id, tenant_id, project_id, severity, alert_type, category, rule_id,
                    title, message, description, affected_entities, alert_metadata,
                    status, approval_status, created_at, updated_at
                )
                VALUES (
                    gen_random_uuid(), $1::uuid, $2::uuid, $3::alertseverity, $4::alerttype,
                    $5, $6::text, $7::text, $7::text, $8::text, $9::jsonb, $10::jsonb,
                    'open'::alertstatus, 'PENDING'::approvalstatus, NOW(), NOW()
                )
                """,
                str(template["tenant_id"]),
                project_id,
                str(template["severity"]),
                str(template["alert_type"]),
                template["category"],
                f"CAPTURA-SEMBRADO-{index}",
                finding["title"],
                finding["description"],
                json.dumps(_as_dict(template["affected_entities"])),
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
