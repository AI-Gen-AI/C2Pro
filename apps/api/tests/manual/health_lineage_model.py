#!/usr/bin/env python3
"""Modelo aislado de la procedencia de la cobertura Health (sin red, sin BD, sin imports del servicio).

Reproduce las tres reglas que deciden qué cobertura presenta Health y a qué revisión
aprobada se atribuye, tal y como quedan en el código tras `c680356`:

1. ``SnapshotWriter``: la clave ``health_approved_revision_id`` se hereda del snapshot
   anterior **solo** si la cobertura se arrastra de él (``NO_NEW_ANALYSIS``).
2. ``is_assessed``: un snapshot está evaluado para una revisión si su clave es esa revisión.
3. ``enqueue_if_pending``: lee el último **contrato** aprobado; si no consta evaluado,
   encola el contrato y marca como no vigente la cobertura que hubiera.

Uso: python3 apps/api/tests/manual/health_lineage_model.py
Sale 0 si los cuatro escenarios se comportan como está documentado.

Es un modelo del criterio, no una ejecución del servicio: no sustituye a las pruebas
unitarias ni a las de PostgreSQL, y no afirma nada sobre datos reales.
"""

from __future__ import annotations

import sys

RESOLVED = "resolved"                 # un análisis nuevo produjo una evaluación válida
UNAVAILABLE = "unavailable"           # hay análisis nuevo y no trae evaluación usable
NO_NEW_ANALYSIS = "no_new_analysis"   # no hay análisis nuevo: se arrastra lo anterior

KEY = "health_approved_revision_id"


def snapshot_writer_counts(
    *, prior_key: str | None, lineage: str, coverage: str | None
) -> dict[str, str]:
    """La condición de `snapshot_writer.py`: heredar la clave solo con arrastre real."""
    counts: dict[str, str] = {}
    if lineage == NO_NEW_ANALYSIS and coverage is not None and prior_key is not None:
        counts[KEY] = prior_key
    return counts


def is_assessed(counts: dict[str, str], revision: str) -> bool:
    """`approved_revision_assessment.is_assessed`: la clave es la revisión evaluada."""
    return counts.get(KEY) == revision


def carries_coverage(coverage: str | None) -> bool:
    return coverage is not None


def enqueue_if_pending(
    *, counts: dict[str, str], coverage: str | None, contract: str | None, approval_readable: bool
) -> tuple[bool, str | None]:
    """Devuelve (¿la cobertura no es vigente?, revisión encolada o None)."""
    if not approval_readable:
        # La aprobación no se pudo leer: su vigencia no se puede probar.
        return carries_coverage(coverage), None
    if contract is None or is_assessed(counts, contract):
        return False, None
    return carries_coverage(coverage), contract


def main() -> int:
    contract_a = "contract-A"
    checks: list[tuple[str, bool]] = []

    # 1. Arrastre genuino: la cobertura es la del contrato A y su clave viaja con ella.
    counts = snapshot_writer_counts(prior_key=contract_a, lineage=NO_NEW_ANALYSIS, coverage="A")
    stale, enqueued = enqueue_if_pending(
        counts=counts, coverage="A", contract=contract_a, approval_readable=True
    )
    checks.append(("arrastre genuino: la clave viaja con la cobertura", counts.get(KEY) == contract_a))
    checks.append(("arrastre genuino: A consta evaluado y no se reencola", (stale, enqueued) == (False, None)))

    # 2. El P1: contrato A evaluado y después un análisis nuevo de la especificación B.
    counts = snapshot_writer_counts(prior_key=contract_a, lineage=RESOLVED, coverage="B")
    stale, enqueued = enqueue_if_pending(
        counts=counts, coverage="B", contract=contract_a, approval_readable=True
    )
    checks.append(("análisis nuevo: la cobertura de B NO hereda la clave de A", KEY not in counts))
    checks.append(("análisis nuevo: A no consta evaluado", not is_assessed(counts, contract_a)))
    checks.append(("análisis nuevo: la lectura encola A", enqueued == contract_a))
    checks.append(("análisis nuevo: la cobertura de B no se presenta como vigente", stale is True))

    # 3. Sin cobertura que arrastrar: la clave desaparece con ella.
    counts = snapshot_writer_counts(prior_key=contract_a, lineage=NO_NEW_ANALYSIS, coverage=None)
    checks.append(("cobertura perdida: la clave se va con ella", KEY not in counts))

    # 4. Aprobación ilegible: no se presenta la cobertura y no se encola nada a ciegas.
    counts = snapshot_writer_counts(prior_key=contract_a, lineage=NO_NEW_ANALYSIS, coverage="A")
    stale, enqueued = enqueue_if_pending(
        counts=counts, coverage="A", contract=contract_a, approval_readable=False
    )
    checks.append(("aprobación ilegible: la cobertura no se presenta", stale is True))
    checks.append(("aprobación ilegible: no se encola a ciegas", enqueued is None))

    failed = 0
    for name, ok in checks:
        failed += 0 if ok else 1
        print(f"{'OK ' if ok else 'MAL'} {name}")
    print()
    print("Lectura: la clave solo viaja con la cobertura que se arrastra; la cobertura de un")
    print("análisis nuevo nunca se atribuye al contrato aprobado, y la lectura de Health la")
    print("marca como no vigente y reencola el contrato.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
