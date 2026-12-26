# Revisión independiente de la PR #1279 (VS-1) frente a las condiciones de M1 — 2026-12-26

| Campo | Valor |
|---|---|
| PR | #1279, DRAFT, rama `fix/vs1-n4-partial-visibility-core-20261120`, HEAD `0e1cf8c29c160a8f8f30671b438fa27b8deead96`, base #1276 `916808c5` |
| Revisor | Claude Code (no es autor de #1279) |
| Método | Lectura estática del diff `916808c5...0e1cf8c2` (19 ficheros). **No se han ejecutado tests**: el contenedor de esta sesión se reemplazó y no hay base desechable. Las ejecuciones citadas (65 PASS, FG-1a run #44710242712) son de los autores y CORE, no mías |
| Dictamen | **PASS_LIMITED técnico sobre las condiciones críticas de M1**, con 1 hallazgo medio y 2 bajos. Funcional: lo que establece FG-1a (`PASS_LIMITED`, con datos sintéticos); la calidad contractual no queda demostrada |

## Condiciones de M1

| M1 | Requisito | En #1279 | Estado |
|---|---|---|---|
| H-02 | Causa tipada de la guarda cross-generation | `N4PriorRunReconciliationRequired(N4BudgetError)` en `n4_incremental_store.py`. El runner la reporta por nombre de tipo y `nodes.py` la compara con `stopped_reason`, sin analizar texto. Todos los manejadores de `N4BudgetError` siguen fallando cerrado | **Resuelto** |
| H-03 | No perder los candidatos de la generación anterior | `ingestion_tasks.py` fija `analysis_n4_run_id/revision_id/source_sha256` **solo** cuando el bloqueo es `N4_PARTIAL_RESULTS` y hay resultados persistidos. Una generación posterior bloqueada por conciliación no los sobrescribe. El GET lee el run fijado | **Resuelto (lógica)**. Lo cubren los tests de los autores; no lo he ejecutado |
| H-04 | Bloqueo en el servidor del POST `/reprocess` | 409 si el bloqueo es uno de los dos códigos N4, **antes de cualquier escritura**. Además, 409 si existe cualquier reserva `RESERVED/UNKNOWN/SETTLED` en la revisión vigente, lo que cubre también los documentos antiguos sin código | **Resuelto** |
| H-07 | GET aislado y sin escrituras | Solo `SELECT`. El documento se resuelve por tenant y proyecto. El run debe coincidir a la vez con tenant, proyecto, documento, revisión vigente (`valid_to IS NULL`), `run_id` y `source_sha256`. La cita solo se marca `N2_EXACT_MATCH` si el claim **y** un span válido de la misma revisión y SHA lo acreditan. `approvable/trusted=false`, `severity=UNASSESSED` | **Resuelto en el diseño**. Lo verifican los tests HTTP con PostgreSQL de los autores |
| — | JOIN con `document_processing_operations` y `one_or_none()` | Sospecha descartada: la tabla tiene `document_id PRIMARY KEY` (`20260928_0711`), así que no hay duplicados | OK |

## Hallazgos

| ID | Severidad | Hallazgo | Recomendación |
|---|---|---|---|
| R-01 | **Media → CORREGIDO** en `13d19970204a2c1e8491eea4de3c3356744c69f0` (autorizado por el propietario): `analysis_blocker_code` tipado en `DocumentListItem`; la UI decide por el código, también para las etiquetas de presupuesto. Backend 38 passed, Vitest 44 passed, `tsc` limpio, hooks pre-commit OK | M1 H-05 **no se había resuelto**. `DocumentListItem` no expone `analysis_blocker_code`, y la página de documentos deduce el estado del **prefijo del texto en inglés** (`statusDetail.startsWith('Partial N4 findings')` y `'An earlier N4 execution'`). Si se cambia o se traduce ese texto (los usuarios trabajan en español), la etiqueta y el enlace al panel desaparecen sin que falle nada | Añadir `analysis_blocker_code` al DTO y a `types/backend`, y decidir en la UI por el código. Es un cambio pequeño |
| R-02 | Baja (producto) | La protección del POST impide **cualquier** reanálisis de una revisión que ya tenga recibos, incluido el flujo `NEEDS_CHANGES` («volver a analizar la misma revisión»). Es coherente con la guarda de #1276, que ya lo impedía al reservar, pero significa que **hoy no existe ninguna vía legítima para reanalizar la misma revisión** | Que CORE decida la vía: continuación sin volver a facturar las ventanas `SETTLED`, o exigir una nueva revisión genuina |
| R-03 | Baja | Si se sube una revisión nueva, los `analysis_n4_*` antiguos siguen en metadata y el GET responde **404** en lugar de `RESULTS_NOT_AVAILABLE`, y la UI lo mostraría como un error | Limpiar `analysis_n4_*` donde ya se limpia `analysis_blocker_code` (`ingestion_tasks.py`, alrededor de la línea 2009), o tratar el run superado como no disponible |

**Sin hallazgos** en: aislamiento de tenant y proyecto, ausencia de escrituras en el GET, bloqueo de la aprobación, ni promoción a HITL, TRUSTED o Score (el grafo sigue terminando con 0 riesgos).

## Contraste con la evidencia de M5
Lo observado con ABB el 21/11 (#1259, comentario 7059011392) —art. 7: **0/6 citas exactas, 6/6 localizables al eliminar solo saltos de línea y encabezado o pie**— confirma en un contrato real la hipótesis de `2026-11-20-m5-sec-recovery`: el comparador de ventana, que exige coincidencia exacta y descarta la cita, desaprovecha citas válidas. Corregirlo sigue siendo una tarea de coste cero, pendiente en VS-2.
