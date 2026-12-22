# Salud B10 (ADR-036)

`GET /api/v1/projects/{project_id}/health` añade `b10` junto al vector anterior. B10 no participa en `dimensions`, `composite_score`, `composite_band`, `composite_trend` ni `risk_coverage` de v0. Los snapshots guardan el informe y sus fuentes en el JSON existente. Un snapshot anterior a B10 sigue siendo legible y no adquiere una puntuación histórica nueva. En la vista actual, una previsión ya vencida no conserva la nota del snapshot; el snapshot original no cambia.

Cada tarjeta tiene `score` (0–100 o `null`), `band`, `reason_code`, `reason_text`, `inputs`, `caps_applied`, `confidence` y `formula_version`. `no_data` no equivale a cero. Los importes y ratios son cadenas decimales, sin conversión de divisa; `0.10` significa 10 %. `*_days` cuenta días naturales. El corte `cutoff` está en UTC. Las referencias de auditoría incluyen `revision_id`, `locator` y el momento en que la fuente podía consultarse.

| Dimensión | Fuente requerida en su puerto | Qué no acredita la fuente por sí sola |
| --- | --- | --- |
| Plazo | Fechas contractuales de #1437, línea base temporal aprobada, vínculo de todos los hitos y previsión validada o fecha real documentada | La propuesta de #1437 y el estado manual no prueban la aprobación ni una fecha real. El vínculo del cronograma debe aportar la revisión y su localizador. |
| Coste | Resumen de #1442, presupuesto adjudicado aprobado, previsión vigente, alcance reconciliado e impuestos comparables | `comparable` en #1442 no prueba la aprobación o el criterio de impuestos; `partial` aporta exclusiones pero nunca una nota. |
| Entregables | Matriz contractual, registro de aceptación, vínculos y fechas verificables | Un documento enviado no acredita aceptación; una actividad de WBS no fija una fecha contractual. |
| Contrato v1 | Revisión aprobada y evidencia por control del catálogo EPC versionado, con criticidad fijada | Una cláusula repetida no suma; un hallazgo pendiente o la ausencia de hallazgos no prueba conformidad. |

La autoridad y la vigencia se resuelven en el adaptador de cada puerto. La carga de un documento, una selección de Presupuesto y un estado manual de alerta son observaciones, no decisiones de aprobación.

## Aprobación de versiones con un uso en Salud

La decisión del orquestador de 22/12/2026 usa el flujo de aprobación de versiones ADR-026/032 para cronogramas y presupuestos. No convierte las aprobaciones genéricas anteriores en aprobaciones de fechas ni importes. No cambia el compuesto v0.

1. Cargar la versión del documento. Para un CSV, usar `document_type=schedule`: se guarda como fuente de Salud sin análisis general. Un contrato no acepta CSV. Para Presupuesto de Salud, usar XLSX con importes, moneda y códigos de partida. Se conservan las exclusiones del lector determinista de Presupuesto.
2. Pedir revisión en `POST /api/v1/documents/{document_id}/revisions/{revision_id}/trust-candidate` con `idempotency_key`, `reason` y uno de estos objetos `health_use`:
   - `schedule_baseline`: `contract_document_id` y `milestones[{key, clause_code, quote_contains, completion}]`. Cada vínculo fija una clave de fila del cronograma y debe identificar exactamente un plazo contractual por código **guardado** y fragmento literal de cita. El código guardado puede ser `3` para citas que empiezan por `3.1` y `3.2`. Solo se marca un fin contractual. No usar coincidencias propuestas ni duplicar el mismo plazo.
   - `schedule_forecast`: `baseline_revision_id`, `valid_until` (fecha y hora con zona). Las fechas vienen del XLSX o CSV exacto. En el CSV, `Hito,Fecha,Dato` distingue `fecha real` de `fecha prevista`; la referencia usa `Hito` y `Fecha de referencia`. Las filas no vinculadas se pueden guardar como contexto, pero no puntúan.
   - `budget_contracted`: `contract_revision_id`, `scope_key`, `tax_basis` (`net` o `gross`).
   - `budget_forecast`: `contracted_revision_id`, `scope_key`, `tax_basis`, `valid_until` (fecha y hora con zona). La comparación exige mismo alcance y criterio fiscal, fuentes completas, moneda compatible y revisión contractual aprobada todavía vigente. La adjudicación de A nunca se hereda por C sin su propia aprobación.
3. Otro usuario humano autorizado del proyecto decide en `POST /api/v1/structured-source-trust/decisions` con los valores exactos de `review_row_id`, `artifact_id`, `artifact_version`, `artifact_hash`, más `decision`, `idempotency_key` y `reason`. Se aplican las reglas existentes de separación de funciones y permisos. La versión conserva la declaración y los datos literales de la fuente. El lector verifica el evento de la decisión, el hash, la revisión, el alcance y la hora del corte; ni un candidato propuesto ni una selección de Presupuesto cuentan como decisiones. No retrotraer la fecha de una selección ni de una aprobación.

## Cálculo y auditoría de Plazo

Los plazos canónicos con fecha fija conservan los requisitos de evidencia y la fórmula de 30 días. Un plazo canónico relativo (`relative_to_event`) con cita verificada se excluye con `exclusion_reason: "Plazo sin fecha fija: depende de un hito"`, sin fecha estimada ni penalización. Con los demás plazos fijos completos y el fin contractual identificado, `coverage` vale `partial` si se excluyó un plazo relativo, o `complete` si no. Si falta evidencia obligatoria, `coverage` es `insufficient` y la nota sigue siendo nula. El corte y los datos de cada cálculo se conservan por snapshot.

Entregables y Contrato v1 aún necesitan registros autorizados propios. Los fixtures prueban formas y fórmulas; no son aprobaciones reales. Una comprobación local HTTP/PostgreSQL no prueba Clerk, entrega de tareas por el broker ni un despliegue.

`apps/api/scripts/verify_b10_source_fixtures.py` valida los seis casos sintéticos con los componentes OpenAPI exactos de integración fijados en el fixture. Para validar otro descendiente disponible en el clon, usar `--deadlines-sha` y `--budget-sha` con el SHA completo. El script no publica ni descarga nada.
