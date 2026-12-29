"""Report possible pre-G5-02 false deadline alerts. This command never writes."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, date, datetime
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from src.alerts.domain.contract_deadline import (
    _PAST_PERFORMANCE,
    CONTRACT_DEADLINE_RULE_ID,
    extract_deadline_candidates,
)

DSN_ENV = "PILOT_AUDIT_DATABASE_URL"
MAX_ROWS = 10_000
SUBJECTS = {
    "garantia": re.compile(r"\b(?:warrant(?:y|ies)|guarantees?|garant[ií]as?)\b", re.I),
    "oferta": re.compile(
        r"\b(?:bids?|tenders?|offers?|proposals?|ofertas?|licitaci[oó]n|propuestas?)\b", re.I
    ),
    "penalizacion": re.compile(
        r"\b(?:liquidated\s+damages|penalt(?:y|ies)|penalizaci[oó]n|penalizaciones|multas?)\b",
        re.I,
    ),
    "hecho_pasado": _PAST_PERFORMANCE,
}

# Creation timestamps for Alert are naive UTC, while stored deadlines use SQL DATE.
ALERTS_SQL = """
    SELECT a.id, a.created_at, a.status::text AS status, a.source_clause_id,
           d.id AS deadline_id, d.retired,
           CASE WHEN d.id IS NOT NULL THEN d.quote ELSE a.alert_metadata->>'quote' END AS quote,
           CASE WHEN d.id IS NOT NULL THEN d.due_date::text
                ELSE a.alert_metadata->>'due_date' END AS due_date
    FROM public.alerts AS a
    LEFT JOIN public.contract_deadlines AS d
      ON d.id = a.id AND d.tenant_id = a.tenant_id AND d.project_id = a.project_id
    WHERE a.tenant_id = %s AND a.project_id = %s AND a.rule_id = %s AND a.created_at < %s
    ORDER BY a.created_at, a.id
    LIMIT %s
"""


class AuditError(ValueError):
    """Safe, non-secret error suitable for an operator's terminal."""


def cutoff_at(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.utcoffset() is not None:
            return result.astimezone(UTC)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("usa una fecha y hora ISO 8601 con zona o Z")


def classify(
    quote: str | None, due_text: str | None, retired: bool | None
) -> tuple[str, list[str]]:
    if retired:
        return "ya_retirada", ["proyeccion_retirada"]
    if not quote or not quote.strip():
        return "revisar", ["sin_cita_guardada"]
    try:
        due = date.fromisoformat(due_text) if due_text else None
    except ValueError:
        return "revisar", ["fecha_guardada_invalida"]
    candidates = extract_deadline_candidates(quote)
    if any(candidate.due == due for candidate in candidates):
        return "conservar", ["obligacion_reconocida"]
    if candidates:
        return "revisar", ["otra_obligacion_en_la_cita"]
    reasons = [name for name, pattern in SUBJECTS.items() if pattern.search(quote)]
    if due is not None and reasons:
        return "proponer_revision_para_limpieza", reasons
    return "revisar", ["sin_fecha_guardada" if due is None else "causa_no_clasificada"]


def audit(dsn: str, tenant: UUID, project: UUID, cutoff: datetime) -> dict:
    if cutoff.utcoffset() is None:
        raise AuditError("El corte necesita zona horaria.")
    utc_cutoff = cutoff.astimezone(UTC)
    with psycopg.connect(dsn, connect_timeout=8, row_factory=dict_row) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '20s'")
            cur.execute("SELECT set_config('app.current_tenant', %s, true)", (str(tenant),))
            cur.execute(
                "SELECT id FROM public.projects WHERE tenant_id = %s AND id = %s", (tenant, project)
            )
            if cur.fetchone() is None:
                raise AuditError(
                    "El proyecto no pertenece al ámbito indicado o el rol no puede leerlo."
                )
            cur.execute(
                ALERTS_SQL,
                (
                    tenant,
                    project,
                    CONTRACT_DEADLINE_RULE_ID,
                    utc_cutoff.replace(tzinfo=None),
                    MAX_ROWS + 1,
                ),
            )
            rows = cur.fetchall()
    if len(rows) > MAX_ROWS:
        raise AuditError("El límite de filas se ha superado; no se emite un informe parcial.")
    alerts = []
    for row in rows:
        result, reasons = classify(row["quote"], row["due_date"], row["retired"])
        alerts.append(
            {
                "alerta_id": str(row["id"]),
                "clausula_id": str(row["source_clause_id"]) if row["source_clause_id"] else None,
                "origen_cita": "proyeccion" if row["deadline_id"] else "metadatos_alerta",
                "estado": row["status"],
                "creada_utc": row["created_at"].replace(tzinfo=UTC).isoformat(),
                "fecha_guardada": row["due_date"],
                "propuesta": result,
                "motivos": reasons,
            }
        )
    return {
        "solo_lectura": True,
        "tenant_id": str(tenant),
        "proyecto_id": str(project),
        "alertas_creadas_antes_de_utc": utc_cutoff.isoformat(),
        "total": len(alerts),
        "por_propuesta": dict(Counter(row["propuesta"] for row in alerts)),
        "alertas": alerts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Auditoría de solo lectura de alertas de plazos del piloto."
    )
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--project", required=True, type=UUID)
    parser.add_argument(
        "--before", required=True, type=cutoff_at, help="instante del despliegue de G5-02"
    )
    args = parser.parse_args(argv)
    if not (dsn := os.environ.get(DSN_ENV)):
        parser.error(f"Falta {DSN_ENV}; configura la conexión de solo lectura de piloto.")
    try:
        report = audit(dsn, args.tenant, args.project, args.before)
    except AuditError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (psycopg.Error, ValueError):
        print(
            "No se pudo leer la base de piloto: comprueba conexión, permisos y esquema.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
