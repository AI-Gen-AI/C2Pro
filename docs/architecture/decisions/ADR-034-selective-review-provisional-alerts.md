# ADR-034: Selective HITL review and provisional alerts for the global contract review

**Status:** Proposed. Approved by the founder on 2026-12-08; becomes Accepted when merged.
**Date:** 2026-12-08
**Decision class:** Trust, HITL and canonical-state architecture
**Amends:** ADR-026 (scope of the gate for `review_global_v1`), ADR-020 (routing policy for review findings)
**Related:** ADR-033 (living risk alerts across revisions)
**Amended by:** ADR-035 (Amendment 2 exposure index is presented as the contractual-risk component of Health; the rules of Amendment 2 are unchanged)

## Context

The global contract review (`C2PRO_N4_ENGINE=review_global_v1`) produces between 30 and 40 findings per contract. Each finding carries:

- a severity proposal;
- a type (RIESGO, INCOHERENCIA or AUSENCIA);
- an EPC control;
- verified quotes;
- a negotiation ask.

Under ADR-026, the whole candidate is gated. Alerts, the summary, coherence and health stay empty until a reviewer has decided every finding. A buyer sees an empty product. Reviewing 38 findings one by one before anything is visible makes the tool impractical. The founder has confirmed that whole-candidate gating was an implementation default, not a product decision.

## Decision

For `review_global_v1` the gate applies **per finding**, not per candidate.

1. **Gated findings.** A finding needs a human decision before it becomes trusted if **any** of the following holds:
   - its proposed severity is CRITICA;
   - its type is INCOHERENCIA (a discrepancy, for example an amount in figures that differs from the amount in words, or contradictory periods between clauses);
   - at least one of its quotes is `NOT_VERIFIED` by the WP4 verifier.
2. **Provisional alerts.** Every finding, gated or not, is materialised as an alert as soon as the run completes. Each alert:
   - is labelled as proposed by AI (`approval_status=PENDING`, `severity_status=PROPOSED_UNVALIDATED`);
   - carries its EPC control, type, quotes with page and verification status, and its negotiation ask.

   These alerts are a provisional read model. They are not trusted ProjectGraph state (ADR-026 §7).
3. **Non-gated findings do not block anything.** ALTA, MEDIA and BAJA findings with verified quotes are shown as "pending confirmation". The user can confirm them or dismiss them ("No procede", with a mandatory reason) from Alertas. Every decision records the actor and a timestamp.
4. **Trusted commit.** Confirming an alert, or approving a gated finding in Revisión, commits that finding exactly once, bound to its candidate hash, as ADR-026 §3–4 requires. A dismissed or rejected finding never becomes trusted.
5. **Trusted aggregates.** Coherence Score and Health remain computed from trusted state only. Until they are, any value shown is labelled provisional, as ADR-026 "Projected Coherence" requires.
6. **The quote guard is never relaxed.** A finding with an unverified quote is always gated (rule 1).

## Consequences

- Alertas, Resumen and the report have content right after analysis.
- The Revisión queue holds only the gated findings, typically fewer than 10 per contract.
- Each alert needs a per-finding commit path and idempotency per (revision, finding hash). Cross-revision reconciliation follows ADR-033.
- The alerts list must show the provisional status without ambiguity.
- The ADR-026 invariants TS-1 and TS-2 still hold at finding granularity.

## Alternatives rejected

- **Keep whole-candidate gating.** The product is empty until a full review is done, and the review takes too long to be practical.
- **Auto-trust every finding.** This breaks the citation-integrity guarantee and lets AI severity proposals stand unreviewed.
- **Gate ALTA as well.** A typical contract would again put 20+ items in the queue. ALTA is visible and confirmable, but not gated.

## Validation

A pilot run on Gate 0 is accepted when all of the following hold:

- alerts appear before any human action;
- Revisión lists only the gated findings;
- confirming or dismissing an alert is audited;
- no Coherence or Health value changes before trusted commits.

## Enmienda 1 (08/12/2026): aceptación automática de hallazgos sin gate

**Estado:** Decisión del propietario de producto (08/12/2026). Se activa con `C2PRO_AUTO_ACCEPT_NON_GATED=1`, además de `C2PRO_SELECTIVE_REVIEW`; por defecto está desactivada.

**Contexto.** Esperar la confirmación humana de hallazgos no gated deja Resumen, Alertas e informe vacíos o provisionales aunque el riesgo de aceptarlos sea bajo y acotado. El gate de B1 (`requires_review`) ya aísla lo que sí necesita una persona.

**Regla.**

- **Hallazgos con gate** (B1 `requires_review`: CRÍTICO o severidad desconocida, `INCOHERENCIA`, citas no verificadas o ausentes): siguen en "Requiere tu decisión" en Revisión, sin cambios.
- **Cualquier otro hallazgo** se acepta automáticamente al terminar el análisis, con el estado visible **"Aceptado por C2Pro"** y sin intervención humana. Cuenta como riesgo vigente en Resumen, Alertas, el informe exportado y Coherence.
- **Anulación humana.** En Alertas, la persona puede anular cualquier hallazgo aceptado automáticamente: **"Confirmar"** (pasa a confirmado por una persona) o **"No procede"** con motivo obligatorio (sale de la proyección TRUSTED y de los riesgos activos). Una decisión humana siempre prevalece sobre la automática. Las decisiones humanas sobre hallazgos ya decididos por una persona mantienen las reglas 409 existentes.
- **Aviso en todas las pantallas:** "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir." (Resumen, Alertas, Revisión, Evidencia y la nota del informe).
- **Recuento visible.** Resumen e informe distinguen siempre: "X confirmados por ti · Y aceptados por C2Pro · Z no proceden · N pendientes de tu decisión".

**Efectos de diseño.**

1. Los hallazgos aceptados automáticamente entran en la proyección **TRUSTED** con procedencia `system:c2pro-auto-accept`, distinguible de una confirmación humana (`acceptance_source`: `AUTO_C2PRO` o `HUMAN`).
2. Se decide como un lote por el mismo camino CAS y bloqueos que una confirmación humana, con **un único avance de proyección** por lote. El candidato original sigue inmutable.
3. **Confirmar** una aceptación automática registra la decisión humana y actualiza la procedencia; la proyección no cambia. **No procede** reconstruye la proyección sin ese hash en una versión nueva que sustituye a la anterior; la versión anterior se conserva y la retirada queda auditada.
4. Coherence y Health pueden usar estos hallazgos, pero deben etiquetar el resultado como **"incluye hallazgos aceptados por C2Pro"** mientras quede alguno sin confirmar por una persona.
5. Una decisión humana siempre gana, incluso si coincide en el tiempo con otra; solo hay un ganador por hallazgo.
6. Esta enmienda sustituye, para los hallazgos sin gate, la alternativa rechazada "Auto-trust every finding" solo en la medida descrita. Los hallazgos con gate nunca se aceptan sin una persona, de modo que la garantía de integridad de las citas y la severidad CRÍTICA no cambian.

**Riesgos aceptados.** Un hallazgo no gated puede ser incorrecto y contar como riesgo vigente hasta que alguien lo anule. Se mitiga con el estado visible, el aviso permanente de IA, el recuento separado y la anulación en un clic.

## Enmienda 2 (11/12/2026): índice de exposición del proyecto solo con el contrato

**Estado:** Decisión del propietario de producto (11/12/2026). Activo cuando `C2PRO_SELECTIVE_REVIEW` está activo y existe una proyección TRUSTED o un candidato B1; no necesita `C2PRO_SCORE_EXPOSURE`.

**Regla.** Con solo el contrato cargado, el proyecto muestra el **Índice de exposición del proyecto**, separado de Coherence (contrato frente a presupuesto y cronograma), que sigue `null` ("no disponible") hasta que existan los tres documentos; `coherence/dashboard` devuelve `null`, nunca 0, para `coherence_score` y `sub_scores` sin la tríada.

- **Validada:** hallazgos de la proyección **TRUSTED** (confirmados por una persona más aceptados por C2Pro).
- **Proyectada:** validada más los hallazgos aún pendientes de decisión, como si se aprobaran.
- Los hallazgos **descartados** ("No procede") y los avisos de cobertura nunca cuentan.
- Una dimensión sin ningún control evaluado queda **Desconocida** (`null`, "Evidencia insuficiente"); no se rellena con 0 ni con 100.
- Cada hallazgo pesa según su severidad (BAJA 0,02; MEDIA 0,06; ALTA 0,12; CRÍTICA 0,25, `exposure_bands_b1.yaml`, revisión `JV1-B1-POLICY-V1`). Son coeficientes de política versionados, no una calibración estadística. Por dimensión: `round(100 * (1 - exp(-suma de pesos)))`; **un valor más alto es peor**: 0 = sin exposición identificada, 100 = saturada (cuatro hallazgos CRÍTICOS en una dimensión dan al menos 60). El valor global es la media ponderada de las dimensiones evaluadas y la proyectada nunca es menor que la validada.
- Los hallazgos pendientes sin gravedad propuesta no se pueden pesar: no entran en la proyección y se informan en `unscored_pending_count`. Si la cobertura del último análisis es `COMPLETE_WITH_GAPS` o `UNKNOWN`, se informa `coverage_incomplete` (con `unexamined_pages` cuando se conoce el total de páginas NOT_EXAMINED): la exposición puede estar infravalorada.

**Tabla control EPC a dimensión** (`EPC_DIMENSION`, la taxonomía B1 §6.2 que ya valida N4; una prueba fija las 20 entradas):

| Dimensión | Controles |
|---|---|
| Presupuesto (BUDGET) | EPC-01 precio/moneda, EPC-02 pagos, EPC-03 garantías, EPC-19 impuestos/permisos |
| Plazo (TIME) | EPC-04 fechas, EPC-05 penalidades por retraso |
| Técnico (TECHNICAL) | EPC-06 rendimiento |
| Calidad (QUALITY) | EPC-14 pruebas de aceptación, EPC-15 defectos/garantía |
| Legal (LEGAL) | EPC-07 responsabilidad, EPC-08 indemnizaciones, EPC-09 terminación, EPC-10 suspensión, EPC-11 fuerza mayor, EPC-16 seguros, EPC-17 confidencialidad/PI, EPC-18 disputas |
| Alcance (SCOPE) | EPC-12 modificaciones, EPC-13 alcance/interfaces, EPC-20 anexos/precedencia |

Sin control conocido, se usa la categoría del propio hallazgo; si tampoco encaja en una de las seis dimensiones, el hallazgo no puntúa. EPC-10 y EPC-11 (suspensión y fuerza mayor) afectan también al plazo; se mantienen en Legal por coherencia con la taxonomía B1 y la validación N4, y se pueden reasignar cambiando una sola entrada de la tabla.

**Riesgo aceptado.** La cobertura incompleta del análisis puede subestimar la exposición; el bloque lo advierte cuando el último análisis declara páginas no examinadas.
