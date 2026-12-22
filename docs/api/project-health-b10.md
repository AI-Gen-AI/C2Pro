# Salud B10 (ADR-036)

`GET /api/v1/projects/{project_id}/health` añade `b10` junto al vector anterior. B10 no participa en `dimensions`, `composite_score`, `composite_band`, `composite_trend` ni `risk_coverage` de v0. Los snapshots guardan el informe y sus fuentes en el JSON existente. Un snapshot anterior a B10 sigue siendo legible y no adquiere una puntuación histórica nueva. En la vista actual, una previsión ya vencida no conserva la nota del snapshot; el snapshot original no cambia.

Cada tarjeta tiene `score` (0–100 o `null`), `band`, `reason_code`, `reason_text`, `inputs`, `caps_applied`, `confidence` y `formula_version`. `no_data` no equivale a cero. Los importes y ratios son cadenas decimales, sin conversión de divisa; `0.10` significa 10 %. `*_days` cuenta días naturales. El corte `cutoff` está en UTC. Las referencias de auditoría incluyen `revision_id`, `locator` y el momento en que la fuente podía consultarse.

| Dimensión | Fuente requerida en su puerto | Qué no acredita la fuente por sí sola |
| --- | --- | --- |
| Plazo | Fechas contractuales de #1437, línea base temporal aprobada, vínculo de todos los hitos y previsión validada o fecha real documentada | La propuesta de #1437 y el estado manual no prueban la aprobación ni una fecha real. El vínculo del cronograma debe aportar la revisión y su localizador. |
| Coste | Resumen de #1442, presupuesto adjudicado aprobado, previsión vigente, alcance reconciliado e impuestos comparables | `comparable` en #1442 no prueba la aprobación o el criterio de impuestos; `partial` aporta exclusiones pero nunca una nota. |
| Entregables | Matriz contractual, registro de aceptación, vínculos y fechas verificables | Un documento enviado no acredita aceptación; una actividad de WBS no fija una fecha contractual. |
| Contrato v1 | Revisión aprobada y evidencia por control del catálogo EPC versionado, con criticidad fijada | Una cláusula repetida no suma; un hallazgo pendiente o la ausencia de hallazgos no prueba conformidad. |

La autoridad y la vigencia de los datos se resuelven en cada adaptador del puerto. No se promueven documentos por el mero hecho de haber sido cargados o procesados. Los puertos de prueba reconstruyen la forma de Plazos (#1437) y Presupuesto (#1442) en integración `c79a1f98` con datos sintéticos y agregan autoridad sintética explícita donde hace falta. No sustituyen la prueba Gate 0 con los adaptadores conectados. Hasta entonces, el backend devuelve motivos accionables para las fuentes no conectadas y no presenta puntuaciones de ejemplo como reales.

## Adaptadores pendientes de conexión

`apps/api/scripts/verify_b10_source_fixtures.py` valida las respuestas sintéticas contra los componentes OpenAPI exactos de los dos commits que indica el fixture. Los objetos Git deben estar disponibles en el clon; para comprobar descendientes ya integrados, se pueden indicar `--deadlines-sha` y `--budget-sha` con el SHA completo. El script no publica ni descarga nada.

Los proyectores de `health/adapters/b10_upstream_projection.py` se ejecutan en las pruebas de puerto, pero todavía no están registrados en producción:

- **Plazo:** pasar filas contractuales del puerto verificado de #1437 y aportar por separado la línea base aprobada, el inventario y vínculo de los hitos obligatorios, los vínculos con las revisiones de previsión o actas reales y la cadencia. No usar `schedule_match`, `proposal`, el último Excel o el estado manual como fuente aprobada. Una revisión C propuesta no reemplaza A. Mantener prueba separada para el fin 3.1 y el inicio 20.1.
- **Coste:** usar las dos selecciones de `BudgetForecastRepository` dentro del alcance de proyecto y tenant. Pasar el resumen y, de forma separada, la vinculación exacta de ambas revisiones con aprobación/validación, impuestos, alcance y cadencia. El resumen trae un máximo de diez desviaciones. Pasar las líneas completas de las selecciones fijadas desde la misma lectura de `snapshots()` como `BudgetLineInventory`. El proyector valida los dos identificadores, códigos únicos, número de partidas, moneda y suma exacta. Un resumen menor es suficiente solo si se demuestra que contiene todas las partidas y reconcilia ambos totales. Una hoja o partida excluida nunca se convierte en total oficial y no produce nota.
- **Entregables y Contrato v1:** conectar `DeliverablesSource` y `ContractSource` solo cuando existan la matriz/registro de aceptación y la revisión EPC autorizadas según ADR-036. No deducirlas de un cronograma, de una oferta, del oráculo del fixture ni del recuento de cláusulas.
- **Composición:** registrar la misma instancia de `B10ScoringService` en `SnapshotWriter(b10=...)` y `run_project_graph_once(b10_scoring=...)` con una sesión de lectura adecuada. Validar ambos escritores de snapshots, los disparos al cambiar una fuente y el endpoint sobre PostgreSQL, en un entorno de prueba aislado. No se hace ninguna migración ni se cambia el formato de respuesta en este paso.
