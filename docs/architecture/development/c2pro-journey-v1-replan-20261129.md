# C2Pro Journey V1: plan de ejecución final (v3, dom 29/11/2026, 21:30)

**Estado:** APROBADO por la Presidencia, con las revisiones de ChatGPT y Gemini conciliadas. **Integrador único L0:** Claude. ChatGPT GPT-6 solo releva mediante traspaso escrito. **Base:** `integration/journey-v1` @ 74ce0aff. Este documento sustituye las fechas, los grupos y el despacho del plan del 21/11. Las decisiones D1–D13 se mantienen salvo donde aquí se indique.

---

## 1. Situación del Complete Journey (29/11)

| Paso del usuario | Estado | Qué falta |
|---|---|---|
| Subir contrato, presupuesto, cronograma y especificación | 🟡 Código listo: A10 cláusulas sin pérdida, A11 páginas y OCR | Despliegue; B6 cruzado (BoQ y cronograma sintéticos) |
| Análisis N4 sin pérdidas silenciosas | 🟡 A2, A3 y A7 fusionados | **A5** (#1316 + correctivos), **A12**, A6 |
| Hallazgos con cita literal y página | 🟡 A9 fusionado | A5, A12, A16 |
| Revisión individual | 🟡 A15 fusionado | A21 (#1297) |
| Score validado/proyectado con 6 subscores | 🔴 | A17 recuperable, A26 fase 2 + A18, ADR-018, A22 |
| Excel / PDF | 🟡 A19 Excel fusionado | A20 PDF |
| Persistencia y re-login | 🟡 | A23 |
| Versiones / What Changed, WBS, RACI, stakeholders, alertas por vencimiento, especificaciones, coherencia entre documentos | ⚪ Sin inventariar | A27, A28, A29 |
| Medición D4 | 🔴 0/6 oráculos | B0, B2, B3, B4, B5, B6 |
| Piloto | 🔴 sigue en 799ce53 (18/11) | A13 + despliegue |

---

## 2. Decisiones conciliadas (Claude × ChatGPT × Gemini → Presidencia)

| # | Tema | Decisión final |
|---|---|---|
| R1 | Mando | **L0 = Claude, integrador único.** Una sola orden por grupo. GPT-6 solo releva con traspaso escrito. |
| R2 | Revisión independiente (LV) | Obligatoria en riesgo alto: A5, A6, A12, A16, A17, A26+A18, A27 y todo PR que cambie aserciones de tests existentes. Plazo del LV: 2,5 h; si vence, revisa un **suplente independiente** (ni el autor ni L0). **El silencio nunca aprueba.** |
| R3 | Evidencia | Para aceptar hace falta CI `ci-status` verde **sobre la composición integrada** (PR contra la rama de integración). Las pruebas locales valen como diagnóstico y se conservan, pero no aceptan. Solo se repite lo afectado por un cambio. Sin hashes JUnit ni re-auditorías por SHA. |
| R4 | A5 | #1316 más **todos** los correctivos que viven en `a008455e`: 57852590, 5c2f864, transporte 429 (f5212b69), `read_projection`, `reserved_model` ≠ `observed_model`, UNKNOWN ≠ 0 USD, `UNCERTAIN_HOLD` sin reintento automático. **Lo que no esté empujado a #1316 el lun 30 a las 11:00 no existe a efectos de integración.** Después se cierran #1301, #1314 y #1315 (tras comprobar que ningún delta se pierde). |
| R5 | Gasto | Se mantiene el **límite vigente de 5 USD**. Regla antes de cada llamada: liquidado + reservas activas + exposición incierta + nueva reserva ≤ límite, sin contar dos veces una misma obligación. Nunca se reintenta una llamada con coste incierto. Los tramos 10/35/75 USD de Gemini son una **propuesta** que decide la Presidencia más adelante, con el coste real medido. Proveedor de la primera corrida: **OpenAI directo**. Anthropic solo si cabe y aporta una decisión. Sin OpenRouter. |
| R6 | Smoke 0 USD | Con el **proveedor sintético del P0b** (sin llamadas facturables), declarado como tal. La corrida con IA real es otro resultado, con GO de la Presidencia. |
| R7 | Decisión humana | **Separada de la evidencia.** `evidence_refs` es inmutable (cita, documento, revisión, página, localización). Severidad, dimensión, aceptación/rechazo, autor, fecha y motivo van en el registro de decisión HITL existente (`review_metadata` / decisión por hallazgo, si el contrato lo permite). Sin rediseñar el modelo. |
| R8 | A17 | Fuera de la primera prueba de extracción: el Score aparece como "pendiente". Implementación mínima reutilizando lo existente: tarea Celery en el worker ya desplegado, idempotente por `(project_id, approved_revision_id)`. Tiene que resolver dos fallos: (a) **aprobación guardada pero tarea no publicada** → la lectura del dashboard expone `evaluation_is_stale` y encola, sin calcular dentro del GET; (b) **evaluación antigua que llega tarde** → no sobrescribe un resultado de una revisión más reciente. Sin migración ni Celery Beat nuevo. #1302 queda aparcado. |
| R9 | Backups | C1 (público) y sintéticos: no bloquean. Antes de **cada despliegue**, `pg_dump` del piloto guardado fuera de Railway. Antes de subir **C2–C6 privados** (mié 2/12): prefijo R2 propio, `pg_dump` cifrado y **restauración comprobada**. Sin contratar Railway Pro. |
| R10 | PDF (A20) | ReportLab (BSD, sin dependencias de sistema) desde `JourneyExportData`. La licencia de PyMuPDF (AGPL o comercial) queda como revisión aparte (X7). No bloquea ninguna prueba. |
| R11 | Contingencias N4 | Timeout o 429 con coste incierto: `UNCERTAIN_HOLD`, sin repetir. Reducir la ventana (12.000 → 9.000) **es un plan nuevo** (nuevo `config_sha`), no un reintento. Si falla la calidad: comparar OpenAI y Anthropic en C1 con A6 antes de tocar el motor (A8). |
| R12 | Alcance EPC | Nada se aplaza en bloque. A28 clasifica cada capacidad en cuatro estados: **funciona** → entra en la aceptación · **implementada pero desconectada** → integración mínima · **defecto bloqueante** → A29 · **falta desarrollo** → incremento con responsable, estimación y fecha. A27 se acepta solo si una revisión nueva produce una comparación correcta y una alerta que cambia o se reabre. La reevaluación considera relaciones: una cláusula idéntica puede verse afectada por un presupuesto o cronograma nuevos. |
| R13 | Aceptación 9/12 | D4 por contrato (C4–C6 a ciegas) **más** las capacidades EPC demostradas. Si queda pendiente alguna esencial, la aceptación se declara **parcial, con su alcance explícito**. D4 no se rebaja. Un defecto nuevo que impida el recorrido sí bloquea. |
| R14 | Reglas de trabajo | Un paquete, un PR (S < 400 líneas). Sin migraciones, triggers, workers ni capas de custodia sin OK de la Presidencia. Fusiones de L0 a las 13:00 y a las 20:00. |

---

## 3. Grupos

| Grupo | Paquetes |
|---|---|
| **G1 · Motor N4** | A5 (#1316 + correctivos), A12, A6, A16, A27 |
| **G2 · Plataforma y piloto** | A13, despliegues, `pg_dump`, R2 aislado, smoke, corridas en el piloto, B5 (con G5) |
| **G3 · Revisión y Score** | Decisión humana separada (R7), A17, A26 fase 2 + A18, borrador ADR-018 |
| **G4 · Interfaz, exportación y E2E** | A21 (#1297), A20, A22, A23 (#1294), A28 (con G5), A29 de interfaz |
| **G5 · Verificación y medición** | LV de riesgo alto, B0 (#1298), B2, B3 (#1295), B4, B5, B6 cruzado, A28 |
| **L0 · Claude** | Integración, fusiones, contratos entre grupos, despliegues a petición de G2, informes a la Presidencia |

---

## 4. Calendario

| Día | Hitos | GO / NO-GO |
|---|---|---|
| **Lun 30** | 11:00 #1316 con todos los correctivos · 13:00 **Despliegue 0** (A13, infraestructura) · fusiones de #1298, #1295 y #1303 · A12 y A6 · A21 en verde · **16:30 smoke 0 USD** con proveedor sintético · 18:00 oráculo C1 con hash · 20:30 **Despliegue 1** (A5+A12+A6+A21) | GO al despliegue 1: smoke completo (documento en `waiting_for_review` con 4 pins, `GET /n4-findings` 200, huecos visibles, aprobación final bloqueada) y CI + LV de A5, A12 y A6 |
| **Mar 1** | 08:30 **primera corrida con IA real** de C1 (OpenAI directo, ≤ 5 USD, GO de la Presidencia) · 11:00 B3/B4/B5 · **12:00 V1** · A28 inventario · A17, decisión humana separada · contrato de campos del Score 12:00 | **V1:** el usuario sube C1, ve hallazgos con cita y página y huecos explícitos, revisa y los recupera tras volver a entrar sin volver a pagar. Si el recall es < 90 %: un ajuste a las 15:00 |
| **Mié 2** | 10:00 restore comprobado + R2 aislado → **GO a datos privados** · C2–C3 · A16, A26p2+A18, A20, A27 · ADR-018 aprobado · oráculos C2–C3 | Prohibido subir C2–C6 sin restore verificado |
| **Jue 3** | A22, A23 en verde, A29 · 16:00 congelación de funcionalidades · 18:30 **Despliegue 2** | E2E verde, Score validado/proyectado visible, Excel/PDF, 0 P0/P1 abiertos |
| **Vie 4** | **12:00 V2** (C1–C3 + B6 cruzado) · calibración de bandas y materialidad · 18:00 congelación de prompts/ventana/modelo (`v2-eval-freeze`) | Cualquier cambio posterior invalida la calibración |
| **Sáb 5 – Dom 6** | Oráculos C4–C6 a ciegas con hash antes del dom 20:00 | Sin hash no hay corridas ciegas |
| **Lun 7 – Mar 8** | Corridas ciegas C4–C6, B3/B4/B5 por contrato · triaje de defectos (sin ajustar prompts) | — |
| **Mié 9** | **17:00 aceptación:** D4 por contrato + capacidades EPC demostradas (o aceptación parcial explícita) y plan de las brechas de A28 | — |

---

## 5. Órdenes para enviar (lunes 30/11, 08:30)

Envía cada bloque a su grupo, en la sesión que ya tiene. En una sesión nueva, pon antes la cabecera.

### Cabecera común (solo en sesiones nuevas)
```
Repo AI-Gen-AI/C2Pro, base integration/journey-v1 (git pull antes de crear rama).
Plan vigente: docs/architecture/development/c2pro-journey-v1-replan-20261129.md (v3; manda sobre el plan del 21/11).
Integrador único: Claude (L0). Solo L0 fusiona. Tú abres el PR contra integration/journey-v1 y avisas.
Reglas: un paquete = un PR (S < 400 líneas); sin migraciones, triggers, workers ni capas de custodia sin OK de la Presidencia;
para aceptar, CI ci-status verde sobre la composición integrada; las pruebas locales sirven de diagnóstico, no de aceptación;
sin hashes JUnit ni re-auditorías por SHA; TDD; sin trailers de atribución; no tocar main; no desplegar (salvo G2 con L0);
datos de contratos reales solo con Anthropic u OpenAI (G5/G2) y nunca en el repo.
Al terminar: nº de PR, SHA, tests y resultado en 5 líneas.
```

### → G1 · Motor N4
```
G1 — lun 30/11 (orden estricto):
1) A5 (#1316), antes de las 11:00: empuja a #1316, sobre 74ce0aff, la composición exacta de los correctivos que hoy viven en a008455e:
   57852590, 5c2f864 (GET terminal exige ledger COMPLETE), transporte 429 (f5212b69), read_projection(session, *, windows),
   reserved_model ≠ observed_model, UNKNOWN nunca = 0 USD, UNCERTAIN_HOLD sin reintento automático.
   Cada correctivo entra una sola vez. Tests de integración PG en CI: (a) un modelo observado distinto bloquea la atribución falsa;
   (b) un 429/timeout con consumo incierto no reintenta; (c) un GET terminal exige ledger COMPLETE.
   Lista en el PR qué commit de #1301/#1314/#1315 queda cubierto (para cerrarlos sin pérdida). Pide LV a G5.
2) A12 (~40 líneas, core/tasks/ingestion_tasks.py): en el camino de éxito/pausa HITL de _run_analysis_graph_best_effort (≈1349)
   devuelve n4_incremental_run_id, n4_incremental_source_sha256 (de result["n4_coverage"]["source_sha256"]) y n4_coverage;
   _analyze_owned fija analysis_n4_run_id/revision_id/source_sha256 y analysis_n4_coverage si el grafo no termina en error y
   run+SHA coinciden; si no coinciden, no hay pin; un run fallido no pisa un pin válido.
   Aceptación: pausa con COMPLETE_WITH_GAPS → 4 campos en BD, GET n4-findings 200 con run_id y huecos. LV.
3) A6: C2PRO_N4_MODEL (sin caída silenciosa a claude-sonnet-4-20250514 ni a FLASH) y C2PRO_N4_MAX_ATTEMPTS
   (bridge → runner; default 2 en el piloto); reserved_model/observed_model visibles en el ledger y en n4-findings. LV.
Mar–mié: A16 (reintentar solo ventanas hueco sobre el mismo run/revisión; el cierre humano queda como HUMAN_WAIVED_GAP en
review_metadata, item_data y metadata del documento con el mismo run/sha; nunca AI_EXAMINED; sin duplicar hallazgos ni abrir
otra revisión). A27 What Changed: previous_snapshot_id cargado; prueba con 2 revisiones del mismo contrato → comparación
correcta + alerta MODIFIED/REOPENED cuando corresponda (considerando cambios de presupuesto/cronograma relacionados).
```

### → G2 · Plataforma y piloto
```
G2 — lun 30/11:
1) A13 (09:00–12:30), en el proyecto Railway c2pro-projectgraph-pilot, servicios C2Pro-Integrated-UAT-API y -Worker:
   - Construir con el target Docker `uat`: el API arranca con scripts/run_uat_api.sh, que el target production borra.
   - Copiar al API las variables C2PRO_N4_* del worker; C2PRO_N12_MODE=off en ambos.
   - Comprobar y dejar desactivados C2PRO_AI_MOCK y C2PRO_SKIP_HITL en el entorno real.
   - Límite: 5 USD total (RUN_USD ≤ 5); WINDOW_USD=0.40; PRIMARY_PROVIDER=openai; presupuesto del tenant configurado.
   - Nuevo apps/api/scripts/journey_v1_pilot_preflight.py: límites (_limits), regla liquidado + reservas + incierto + nueva ≤ límite,
     N12 off, sin mock, tesseract presente, cabecera Alembic = BD.
   - Runbook docs/runbooks/journey-v1-pilot.md con vuelta atrás a 799ce53 (deploys f3716377 / 484e6996) y el smoke.
   - Sin real_ai_governor.
2) Antes de CADA despliegue: pg_dump del piloto guardado fuera de Railway.
3) 13:00 Despliegue 0 (74ce0aff + A13) con L0: health + preflight. Si falla, vuelta atrás y aviso.
4) 16:30 Smoke 0 USD con el proveedor sintético del P0b (verifica que no sale ninguna llamada facturable): documento sintético B6 →
   waiting_for_review con 4 pins, GET n4-findings 200, huecos visibles en la UI, aprobación final bloqueada.
   Informe a L0 y a la Presidencia.
5) 20:30 Despliegue 1 cuando L0 lo indique.
Mar 1: 08:30 corrida real de C1 (OpenAI directo, ≤ 5 USD) solo con el GO de la Presidencia; coste por ventana a G5.
Mié 2, antes de las 10:00: prefijo R2 propio para UAT + pg_dump cifrado + pg_restore comprobado en una BD aislada. Sin esto no se sube C2–C6.
```

### → G3 · Revisión y Score
```
G3 — lun 30 / mar 1:
1) #1302 queda APARCADO (no cerrar).
2) Decisión humana separada de la evidencia: confirma con el código que review_metadata / la decisión por hallazgo admite severidad,
   dimensión, decisión, autor, fecha y motivo SIN tocar evidence_refs; si hace falta, una entrada tipada en el registro de decisión
   existente (sin migración). PR pequeño.
3) A17 mínimo: tarea Celery en el worker existente, idempotente por (project_id, approved_revision_id), encolada tras un APPROVE/resume
   final con éxito (nunca por decisiones por hallazgo, reject, 409 o 502). El dashboard expone evaluation_is_stale y, si procede,
   ENCOLA la misma tarea (sin calcular en el GET). Un resultado de una revisión antigua nunca sobrescribe el de una más reciente.
   Tests: aprobación guardada sin tarea publicada → se recupera; doble clic → una evaluación; resultado tardío → descartado. LV.
4) Borrador ADR-018 (Score = estado del proyecto; validado + proyectado; confirmado ≠ mitigado; null = UNKNOWN).
5) Contrato de campos del Score a G4 el martes a las 12:00. Mié: A26 fase 2 + A18 en UN PR (bloque exposure{validated, projected,
   sub_scores[6], pending_reason} tras C2PRO_SCORE_EXPOSURE=1; huecos → validado PENDING; sin evidencia → null; correcciones humanas
   leídas del registro de decisión). LV.
```

### → G4 · Interfaz, exportación y E2E
```
G4 — lun 30:
1) A21 (#1297): CI en verde hoy; nombres accesibles; "Section k of N not analyzed — Retry"; estado de la cita (VERIFIED_PDF frente a
   VERIFIED_N2_ONLY); aprobación final deshabilitada con huecos o citas inválidas; corrección de severidad/dimensión contra el
   registro de decisión de G3. Objetivo: fusión a las 20:00.
2) A23 (#1294): entorno desechable (docker-compose.test.yml, Clerk de prueba, proveedor sintético). Flujo login → ingesta → HITL →
   aprobación → logout/login sin nueva inferencia + denegación cross-tenant. Verde el jueves a las 16:00.
Mar–jue:
3) A20 PDF con ReportLab desde JourneyExportData: hallazgos con cita y página, Score, aviso de huecos.
4) A22 con el contrato de campos de G3: Score validado frente a proyectado, 6 dimensiones, UNKNOWN/PENDING, cobertura.
5) A28 (con G5) el martes en el piloto con C1 + B6: WBS, stakeholders/RACI, alertas por vencimiento, especificaciones, coherencia
   contrato-BoQ-cronograma, Current State/What Changed → tabla con 4 estados (funciona / desconectada / defecto bloqueante /
   falta desarrollo, con estimación). Mié–jue: A29 de interfaz para los bloqueos.
```

### → G5 · Verificación y medición
```
G5 — lun 30:
A) LV de riesgo alto (plazo 2,5 h; si no llegas, avisa a L0 para que asigne suplente independiente): A5 (#1316 con los correctivos),
   A12, A6; después A17, A16, A26+A18 y A27. Revisa criterios, tests debilitados, ledger y gasto. Respuesta: APROBADO / CAMBIOS (archivo:línea).
B) Medición:
   - B0 (#1298) y B3 (#1295): cerrar la QA hoy para que L0 los fusione.
   - B4: puntuación D4 por contrato (recall de críticos, citas literales con página, total_windows = examined + gaps explícitos,
     ruido, coste y latencia), con fixtures sintéticos, antes de las 18:00.
   - B5: conciliar ledger y consola del proveedor; regla liquidado + reservas + incierto + nueva ≤ límite.
   - B6 cruzado: BoQ y cronograma SINTÉTICOS con incoherencias sembradas y anotadas (p. ej. +300.000 EUR, +92 días, FAT +21 días,
     calidad de material distinta de la especificada) para C1 y luego C2–C3.
   - B2: prerrelleno del oráculo C1 (unión OpenAI + Claude) antes de las 12:00. La Presidencia lo valida de 17:00 a 18:00 y se fija con hash.
   - A28 con G4 el martes.
Datos privados solo con Anthropic u OpenAI y solo después del GO de datos privados (mié 2, 10:00).
```

### → GPT-6 (suplente de L0)
```
Plan v3 aprobado. Claude es el integrador único (L0). Tú no fusionas ni despachas salvo traspaso escrito de Claude o de la Presidencia.
Tu papel esta semana: revisor suplente independiente cuando G5 no llegue en 2,5 h (nunca de PR que hayas escrito tú) y revisión
de los informes V1/V2 para la Presidencia.
```

### Presidencia (Jesús) — lunes
1. 08:30: envía estas órdenes.
2. Aprueba R7 (decisión humana separada de la evidencia) y R5 (5 USD y OpenAI directo para la primera corrida).
3. 17:00–18:00: valida el oráculo C1.
4. Después del smoke de las 16:30: da el **GO** a la corrida real del martes a las 08:30.
5. Avisa a Claude a las 13:00 y a las 20:00 para las fusiones.
