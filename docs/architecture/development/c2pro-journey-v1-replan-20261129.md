# C2Pro Journey V1: replanificación y despacho (dom 29/11/2026)

**Dirección:** Claude (integrador L0; suplente ChatGPT GPT-6). **Base:** `integration/journey-v1` @ 74ce0aff. Sustituye las fechas y el despacho del plan del 21/11. Las decisiones D1–D13 se mantienen, salvo las fechas.

---

## 1. Situación del journey completo

| Paso del usuario | Estado | Qué falta |
|---|---|---|
| Subir contrato (+ cronograma y presupuesto) | 🟡 Código listo: A10 cláusulas sin pérdida, A11 páginas y OCR | Despliegue; sintéticos de cronograma/presupuesto (B6) sin acreditar |
| Análisis N4 sin pérdidas silenciosas | 🟡 A2 + A3 + A7 fusionados | **A5** (#1316: salida estructurada, 8k/16k, citas con cifras); **A12** (sin él, `n4-findings` sale vacío tras la pausa HITL); A6 (modelo único + interruptor de reintentos) |
| Hallazgos con cita literal y página | 🟡 A9 localizador fusionado | A5 + A12; A16 (reintentar huecos) |
| Revisión individual | 🟡 A15 (bloqueo con huecos) fusionado | A21 (#1297, NO-GO de UX pendiente) |
| Score validado + proyectado, 6 subscores | 🔴 | A17 mínimo, A26 fase 2 + A18, enmienda ADR-018, A22 |
| Excel / PDF | 🟡 A19 Excel fusionado | A20 PDF |
| Persistencia tras volver a entrar | 🟡 Lecturas en BD existentes | Comprobación E2E (A23) |
| Medición contra oráculo (D4) | 🔴 0 oráculos validados | B2, B3 (#1295), B4, B0 (#1298) |
| **Piloto desplegado** | 🔴 **Sigue en 799ce53 (18/11)** | A13 + despliegue |

**Diagnóstico:** el núcleo N4 está bien construido, pero desde el 24/11 23:39 no se ha fusionado nada. Hay dos razones:
- **A5 se fragmentó en 4 PR.** #1316 contiene a #1301, #1314 y #1315.
- **A17 creció a 2.719 líneas**, con migración, trigger y Celery Beat, y quedó bloqueado por infraestructura (`createdb`).

Además, las auditorías y evidencias de cada SHA ocupan más ciclos que el producto.

**Hallazgos nuevos del planner (verificados por Claude en Railway):**
1. **El arranque del API del piloto se rompe con el Dockerfile actual.** El servicio API arranca con `bash scripts/run_uat_api.sh`, y la etapa final por defecto del Dockerfile (`production`) borra ese script. El piloto hay que construirlo con el target `uat`.
2. **Las variables N4 (`C2PRO_N4_GRAPH_*`) solo existen en el worker.** El API reanuda el grafo tras HITL y también las necesita.
3. **API y worker tienen `C2PRO_AI_MOCK` y `C2PRO_SKIP_HITL` definidos.** Hay que comprobar su valor en el preflight.
4. **Los interruptores `C2PRO_N4_MAX_ATTEMPTS`, `C2PRO_N4_MODEL`, `C2PRO_N4_ENGINE` y `C2PRO_SCORE_MATERIALITY_GATE` no existen en el código.** A6 crea los dos primeros.
5. **No hay migraciones desde 799ce53.** Volver atrás sigue siendo inmediato, siempre que no se fusione #1302.

## 2. Reglas a partir de mañana (para todos)

1. **Un paquete = un PR.** Los paquetes S tienen menos de 400 líneas. No se abren "candidatos" paralelos del mismo paquete.
2. **Sin tu OK no entran migraciones, triggers, workers nuevos ni capas de escrow o custodia.**
3. **La evidencia es CI `ci-status` en verde + LV solo en riesgo alto:** A5, A12, A16, A17, A26/A18 y cualquier PR que cambie aserciones de tests. No se exigen hashes JUnit, re-auditorías de cada SHA ni estados "global NO_GO" en los PR.
4. **El integrador fusiona a las 13:00 y a las 20:00.** El auditor (LV) responde en ≤ 3 h. **En riesgo alto, sin LV no se fusiona** (el silencio no aprueba). Un único integrador activo: Claude; GPT-6 solo releva con traspaso explícito por escrito.
5. **Los despliegues al piloto son automáticos con CI verde** (preautorizado), con el target `uat`, el preflight en verde y un **`pg_dump` previo** de la BD del piloto guardado fuera de Railway (no hay backups nativos).

## 3. Grupos y asignación

| Grupo | Ámbito | Paquetes |
|---|---|---|
| **G1 · Motor N4** | runner, proveedor, ingesta del run | A5 (#1316), A12, A6, A16 (A16b y A8 solo si V1 los pide) |
| **G2 · Plataforma y piloto** | Railway, Docker, variables, gasto | A13, despliegues 0/1/2, B5, ejecución de runs en el piloto |
| **G3 · Revisión y Score** | HITL, coherencia, ADR-018 | A17 mínimo, A26 fase 2 + A18 (un PR), borrador de la enmienda ADR-018 |
| **G4 · Interfaz, exportación y E2E** | apps/web, reporting, e2e | A21 (#1297), A20, A22, A23 (#1294) |
| **G5 · Verificación y medición** | LV de solo lectura + banco de evaluación | LV de riesgo alto; B0 (#1298), B2, B3 (#1295), B4, B6 |
| **L0 · Integrador** | fusiones, contrato entre grupos | Claude; suplente GPT-6 |

Privacidad (sin cambios): contratos privados solo con Anthropic u OpenAI. Gemini, DeepSeek, OpenCode, OpenClaw y Hermes trabajan solo con código y datos sintéticos.

## 4. Calendario (umbral D4 sin cambios)

| Día | G1 | G2 | G3 | G4 | G5 | L0 / Fundador |
|---|---|---|---|---|---|---|
| **Lun 30** | A5 (LV y fusión); A12 09–13; A6 13–17 | A13 09–12; **Despliegue 0 (74ce0aff, solo infraestructura) 13:00**; **Despliegue 1 (A5+A12+A6+A17) ~20:30** | A17 mínimo 09–15; borrador ADR-018 | Cierre de A21; triage de A23; empieza A20 | LV de A5, A12, A6 y A17; prerrelleno del oráculo C1 09–12; B4 sintético; SQL de B5 | L0 fusiona #1298, #1303 y #1295, y #1316 tras LV; cierra #1301, #1314 y #1315; aparca #1302. **Fundador: topes de consola 09:00; decisión `evidence_refs`; oráculo C1 17–18** |
| **Mar 1** | A16 | Run SolarMax 08:00; control de gasto | Contrato de campos del Score 12:00; A26p2+A18 | Fusión de A21; A20; maqueta de A22 | Brazo directo C1; **B4 11:00**; prerrelleno C2–C3; B6 | **V1 12:00** (modelo/proveedor; ¿A8?). Si falla: cambio de variable y nuevo run a las 15:00. **Fundador: oráculo C2** |
| **Mié 2** | PR A16 18:00 | Runs C2–C3 | PR A26p2+A18 18:00 | Fusión de A20; A22 contra el API real | B3/B4 sobre C2–C3; LV | **Fundador: oráculo C3 y aprobación ADR-018** |
| **Jue 3** | Correcciones | **Despliegue 2 18:00** | Correcciones | **A23 en verde 16:00** | LV final V2 | Congelación de fusiones 12:00 |
| **Vie 4** | Solo defectos | Smoke | — | — | Prerrelleno C4–C6 (quien no ajusta prompts) | **V2 12:00**; calibración de bandas y materialidad; **congelación de prompts 18:00** |
| **Sáb 5 – Dom 6** | — | — | — | — | — | **Fundador: oráculos C4–C6 a ciegas, hash antes del dom 20:00** |
| **Lun 7** | — | Runs de aceptación C4–C6 | — | — | B3 + B4 | — |
| **Mar 8** | Defectos | Margen | — | — | Métricas D4 | Revisión del fundador en la interfaz |
| **Mié 9** | — | — | — | — | Auditoría | **Aceptación 17:00** |

**Ruta crítica:** A5 + A12 → A13 → Despliegue 1 (lun 20:30) → SolarMax + oráculo C1 + B3 + B4 → **V1 (mar 1)** → A26p2/A18 + ADR-018 → A22 → A23 en verde → Despliegue 2 (jue 3) → **V2 (vie 4)** → oráculos C4–C6 con hash → **Aceptación (mié 9)**.

**Interruptores:**

| Riesgo | Interruptor |
|---|---|
| El despliegue rompe el piloto | Redesplegar 799ce53 |
| N4 no llega al umbral | `C2PRO_N4_GRAPH_PRIMARY_PROVIDER=openai` o `C2PRO_N4_MODEL`; después, A8 |
| Gasto | `RUN_USD=5` (límite UAT vigente); `C2PRO_N4_MAX_ATTEMPTS=1` (A6); nunca reintentar con un cargo previo incierto (UNKNOWN) |
| Score por exposición sin calibrar | `C2PRO_SCORE_EXPOSURE=0` (V2 parcial, decide el fundador) |
| Oráculos C4–C6 sin hash el domingo | La aceptación pasa al margen; no se reduce el corpus |

---

## 5. Instrucciones para enviar

Mándalas el **lunes a las 08:30**, una por grupo, en la sesión que ya tiene cada uno. Si abres una sesión nueva, pon delante la **cabecera común**.

### Cabecera común (solo en sesiones nuevas)
```
Repo AI-Gen-AI/C2Pro, base integration/journey-v1 (git pull antes de crear rama).
Plan vigente: docs/architecture/development/c2pro-journey-v1-plan-20261121.md + c2pro-journey-v1-replan-20261129.md (la replanificación manda en fechas, grupos y reglas).
Reglas: un paquete = un PR (<400 líneas en tamaño S); no migraciones/triggers/workers/escrow sin OK del fundador;
evidencia = CI ci-status verde + LV solo en riesgo alto; sin hashes JUnit ni re-auditorías por SHA; TDD; sin trailers de atribución;
nunca datos de contratos reales salvo G5 con Anthropic/OpenAI; no tocar main; no desplegar salvo G2; no fusionar (fusiona L0).
Al terminar: nº de PR, SHA, tests ejecutados y resultado, en 5 líneas.
```

### → G1 · Motor N4
```
G1 — lunes 30/11. Orden estricto:
1) A5: el PR válido es #1316 (contiene #1301, #1314, #1315 y la cadena N4 reciente). Antes del LV, corrige e incorpora el P0 de atribución económica ya detectado. No añadas más capas. L0 cierra los otros tres.
2) A12 (09:00–13:00, ~40 líneas, solo core/tasks/ingestion_tasks.py): en el camino de éxito/pausa HITL de _run_analysis_graph_best_effort (≈1349) devuelve n4_incremental_run_id, n4_incremental_source_sha256 (de result["n4_coverage"]["source_sha256"]) y n4_coverage; en _analyze_owned fija analysis_n4_run_id/revision_id/source_sha256 y analysis_n4_coverage siempre que el grafo no termine en error y run+SHA coincidan (si no coinciden, no fijes nada). Un run sin resultados no pisa el pin anterior.
   Aceptación: documento en waiting_for_review con COMPLETE_WITH_GAPS → 4 campos en metadata, sin AnalysisIncompleteRetryableError; GET n4-findings → 200 con run_id; identidad distinta → sin pin.
   Verificación: pytest tests/unit/core/tasks/test_ingestion_analysis_retry_flag.py tests/core/test_ingestion_task_contract.py -q y C2PRO_N4_SCRATCH_DSN=$DSN pytest tests/unit/analysis/test_vs1_n4_http_pg.py -q. Pide LV.
3) A6 (13:00–17:00): C2PRO_N4_MODEL (override solo para N4, sin caída silenciosa a claude-sonnet-4-20250514 ni a FLASH) y C2PRO_N4_MAX_ATTEMPTS pasado del bridge al runner (default 3). Modelo en reservations.model_name y en n4-findings.
4) Martes: A16 (reintentar huecos + cierre manual). El cierre manual escribe A LA VEZ review_metadata.analysis_n4_coverage, item_data.n4_coverage y la metadata del documento con el mismo (run_id, sha); el reintento adopta el mismo run y no abre una segunda revisión. Partir en 2 subllamadas (A16b) y el motor directo (A8) SOLO si V1 lo pide.
5) Martes–miércoles: A27 What Changed: previous_snapshot_id deja de ser None en core/tasks/project_graph_tasks.py (cargar el snapshot de la revisión anterior); test con 2 revisiones del mismo contrato.
```

### → G2 · Plataforma y piloto
```
G2 — lunes 30/11.
1) A13 (09:00–12:00):
   - Railway proyecto c2pro-projectgraph-pilot, servicios C2Pro-Integrated-UAT-API y -Worker: construir con el target Docker `uat` (el API arranca con scripts/run_uat_api.sh, que el target production borra).
   - Copiar al API las variables N4 del worker (C2PRO_N4_GRAPH_LEDGER_ENABLED=1, RUN_USD=5 (límite UAT vigente), WINDOW_CHARS=12000, WINDOW_USD=0.40, PRIMARY_PROVIDER=anthropic, C2PRO_N4_UAT_*) y añadir C2PRO_N12_MODE=off en ambos.
   - Verificar el valor de C2PRO_AI_MOCK y C2PRO_SKIP_HITL: deben estar desactivados.
   - Presupuesto mensual del tenant configurado.
   - Nuevo apps/api/scripts/journey_v1_pilot_preflight.py (~80 líneas): variables y límites (_limits del bridge), N12 off, AI_MOCK ausente, tesseract presente, cabecera Alembic = BD.
   - Runbook docs/runbooks/journey-v1-pilot.md con la vuelta atrás a 799ce53 (deploy f3716377 / 484e6996) y el smoke.
   - Sin gobernador real_ai_governor (es de CI).
   - Antes de CADA despliegue: pg_dump de la BD del piloto guardado fuera de Railway (no hay backups nativos). Sin contratar Pro.
   - Nunca reintentar con un cargo incierto (UNKNOWN): verificarlo en el preflight.
2) Despliegue 0 (13:00): 74ce0aff tal cual, solo para probar la infraestructura; health + preflight. Si falla, vuelta atrás a 799ce53 y aviso.
3) Despliegue 1 (~20:30), cuando L0 avise de que A5+A12+A6+A17 están fusionados y el CI está en verde. Envía SHA y resultado del smoke a L0 y al fundador.
4) Martes 08:00: subir SolarMax por el journey en el piloto y pasar el run (coste, ventanas, cobertura) a G5. Informe diario de gasto (B5).
```

### → G3 · Revisión y Score
```
G3 — lunes 30/11.
1) PR #1302 (A17 durable, 2.719 líneas, migración + trigger + Celery) queda APARCADO para después de V1. No lo cierres.
2) A17 mínimo (09:00–15:00, ~120 líneas + ~80 de tests, SIN migración ni worker), en un PR nuevo:
   - coherence/application/project_evaluation.py: evaluate_project_after_approval(tenant_id, project_id, actor_user_id) con sesión propia get_session_with_tenant, llama a coherence.router.evaluate_project_coherence (import perezoso), captura todo (incluido 404 sin cláusulas) y registra el fallo; espera mínima de 5 min por proyecto. Más evaluation_is_stale(...) (último APPROVED vs última evaluación, en UTC).
   - modules/hitl/adapters/http/router.py: BackgroundTasks en approve_item (tras _approve_and_resume_workflow y en la rama legacy) y en resume_workflow (solo APPROVE con estado resumed/approved).
   - Respaldo: get_coherence_dashboard programa la evaluación si está desactualizada y devuelve evaluation_refresh_scheduled.
   Aceptación: APPROVE final → CoherenceResult o evento withheld sin pulsar Evaluate; POST /coherence/evaluate sin cambios; reject, decisiones por hallazgo, 409 n4_coverage_gaps y 502 no programan nada; además (1) una aprobación posterior nunca queda ignorada aunque el API se reinicie (el respaldo del dashboard la detecta); (2) nunca hay dos evaluaciones simultáneas del mismo proyecto; (3) el Score corresponde a la revisión vigente.
   Pide LV.
3) Borrador de la enmienda ADR-018: un único Score visible = estado del proyecto (exposición vigente; validado + proyectado). Lo aprueba el fundador el miércoles.
4) Martes: A26 fase 2 + A18 en UN PR.
   - Bloque nuevo `exposure{validated, projected, sub_scores, pending_reason}` tras C2PRO_SCORE_EXPOSURE=1, sin reutilizar trusted_score/projected_score de #714.
   - Severidad de severity_proposed (A5); dimensión de la taxonomía; "riesgo aceptado" = CONFIRMED (mantiene el impacto); mitigación verificada fuera de V2.
   - Flag de materialidad apagado por defecto; Score "Pending" con huecos.
   - Contrato de campos congelado y enviado a G4 el martes a las 12:00. PR el miércoles a las 18:00 con LV.
```

### → G4 · Interfaz, exportación y E2E
```
G4 — lunes 30/11.
1) A21 (#1297): cierra el NO-GO de UX (nombres accesibles en botones, ventanas bloqueadas visibles con "Section k of N not analyzed — Retry", test de navegación). Mismo PR. Objetivo: fusión el martes a las 13:00.
2) A23 (#1294): monta el entorno desechable (docker-compose.test.yml, usuario Clerk de prueba, proveedor sintético del P0b) para que el ROJO sea funcional. Solo sintéticos. Verde el jueves a las 16:00.
3) A20: PDF con PyMuPDF Story desde el mismo JourneyExportData que A19 (sin dependencias nuevas; la licencia no bloquea). PR el martes.
4) Martes: A28 con G5. Inventario funcional en el piloto con SolarMax + sintéticos: WBS, stakeholders/RACI, alertas por vencimientos, especificaciones técnicas, coherencia contrato-presupuesto-cronograma, Current State. Tabla funciona/falla/falta para L0. Miércoles–jueves: A29, solo los bloqueos.
5) A22: espera el contrato de campos de G3 (martes 12:00). Muestra Score validado y proyectado, pendientes y cobertura, y vuelve a pedir el dashboard una vez si evaluation_refresh_scheduled=true. Decide con G3 si convive con ProjectedCoherencePanel o lo sustituye. PR el miércoles.
```

### → G5 · Verificación y medición
```
G5 — lunes 30/11.
A) LV (solo lectura, ≤3 h por PR, APROBADO / CAMBIOS con archivo:línea): #1316 (A5), A12, A6, A17 mínimo; después A16 y A26p2+A18. No pidas hashes JUnit ni re-auditoría de cada SHA: revisa los criterios del paquete, los tests debilitados y la seguridad del ledger.
B) Medición:
   - B0 (#1298): cierra la QA abierta para que L0 lo fusione hoy.
   - B2: prerrellena el oráculo de C1 (SolarMax, público) con OpenAI y Claude (unión) antes de las 12:00. El fundador lo valida de 17:00 a 18:00 y se fija con hash. C2–C3 el martes, tras B0.
   - B3 (#1295): cierra la re-auditoría para que se fusione hoy; brazo directo sobre C1 el martes.
   - B4: puntuación D4 determinista con fixtures sintéticos, lista antes del lunes a las 20:00.
   - B6: confirma el estado de los cronogramas/presupuestos sintéticos de C1–C3; si faltan, generarlos el martes (OpenAI), marcados SINTÉTICO, con incoherencias sembradas.
Datos reales: solo en el Drive privado; Claude/OpenAI como únicos modelos.
```

### → L0 · Integrador suplente (ChatGPT GPT-6)
```
L0 suplente — lunes 30/11. Claude dirige y fusiona; actúas si Claude no responde en 2 h.
Hoy, en este orden: #1298 (B0) y #1295 (B3) tras cerrar su QA; #1303 (A26 fase 1, módulo puro); #1316 (A5) tras LV de G5.
Cierra #1301, #1314 y #1315 como reemplazados por #1316. #1302 queda abierto y aparcado.
Ventanas de fusión: 13:00 y 20:00. Sin migraciones nuevas hasta después de V2.
```

### Tú (Jesús) — lunes
1. 09:00: topes de gasto en las consolas de Anthropic y OpenAI.
2. Decide sobre la corrección de severidad/dimensión del revisor:
   - **(a) guardarla en `evidence_refs`** (recomendado; sin migración, la columna ya existe);
   - **(b) aplazarla tras V2.**
3. 17:00–18:00: valida el oráculo de C1.
4. Avísame a las 13:00 y a las 20:00 con el estado de los PR para fusionar.

---

## 6. Correcciones tras la revisión de ChatGPT (29/11, 19:52)

| Punto de ChatGPT | Valoración | Cambio |
|---|---|---|
| No perder la cadena N4 de los últimos días (identidad, reservas, multiventana, deduplicación, GET paginado) | **Correcto.** #1316 contiene #1301, #1314 y #1315 | A5 = #1316 **con el P0 de atribución económica corregido** antes del LV. No se fusiona ninguna versión anterior |
| Presupuesto: límite UAT vigente de 5 USD | **Correcto** (no lo tenía) | `RUN_USD=5`. Matiz: 23 × 0,40 = 9,20 USD no se expone a la vez; el runner reserva ventana a ventana y se para al tope (deja huecos visibles). Coste real esperado: ~1,2–2 USD/run |
| Empezar con OpenAI directo | Aceptable | V1: un run con proveedor primario `openai` y otro con `anthropic` sobre C1 si caben en 5 USD; si no, el que elija el fundador |
| Sin reintentos con cargo incierto | Ya cubierto (A2: UNKNOWN solo se liquida de forma pesimista y explícita) | Se hace explícito en el preflight |
| PostgreSQL/Redis sin backups nativos | **Correcto** | `pg_dump` antes de cada despliegue (G2). Sin contratar Pro |
| A17: BackgroundTasks no sobrevive a una caída | **Correcto**; el respaldo por desactualización ya estaba, faltaban criterios | A17 añade 3 criterios: (1) una aprobación posterior nunca queda ignorada; (2) nunca hay dos evaluaciones simultáneas del mismo proyecto; (3) el Score corresponde a la revisión vigente |
| Un solo integrador; traspaso explícito; quitar el "silencio de 3 h aprueba" | **Correcto** | Regla 4 corregida |
| El Complete Journey es más que contratos: especificaciones, versiones/What Changed, alertas por vencimientos, WBS, RACI/stakeholders | **Correcto en el alcance.** Construirlo todo antes del 9/12 no es realista | Entran en la aceptación con un **criterio de "funciona con datos reales"** (no D4): se verifica lo existente y solo se corrigen bloqueos. Lo que no esté listo el 9/12 queda como V1.1, con fecha |
| Despliegue solo con los bloqueos resueltos | Parcial | Se mantiene tu preautorización con CI verde, pero añadiendo target `uat`, preflight y `pg_dump`. El despliegue 0 es solo de infraestructura y tiene vuelta atrás inmediata |

### Nuevos paquetes de alcance (Complete Journey)
- **A27 · What Changed / versiones (G1, S):** `previous_snapshot_id` sigue fijo a `None` (`core/tasks/project_graph_tasks.py`). Cargar el último snapshot de la revisión anterior y probarlo con 2 revisiones del mismo contrato. Martes–miércoles.
- **A28 · Inventario funcional del resto del journey (G4 + G5, XS):** el martes, con SolarMax y los sintéticos de B6, comprobar en el piloto WBS (N5), stakeholders/RACI (N6/N7), alertas por vencimientos, especificaciones técnicas, coherencia contrato-presupuesto-cronograma y Current State. Resultado: tabla funciona / falla / falta.
- **A29 · Correcciones de bloqueo del inventario (G3/G4):** solo lo que impida al usuario completar el recorrido. Miércoles–jueves.
- **Aceptación del 9/12:** D4 sobre C4–C6 (contratos) **más** una lista de verificación del Complete Journey sobre un expediente completo (contrato + cronograma + presupuesto + especificación).
