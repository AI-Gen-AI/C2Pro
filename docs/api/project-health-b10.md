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

## Lecturas conectadas y límites de autoridad

`SnapshotWriter` y el escritor del grafo crean la misma composición `integrated_b10_scoring` con la sesión de su transacción y el alcance de proyecto y tenant. El endpoint lee el snapshot persistido. El compuesto v0 no cambia.

- **Plazo:** lee las filas contractuales canónicas actuales, sin usar sus fechas como fechas oficiales de Salud. Para puntuar faltan el registro de línea base aprobada, el inventario de hitos obligatorios y sus vínculos aprobados con revisiones de previsión o actas reales y con la cadencia. No usar `schedule_match`, `proposal`, el último Excel o el estado manual como autoridad. Una revisión C propuesta no reemplaza A.
- **Coste:** lee las dos selecciones actuales de Presupuesto en una consulta. Si una selección es posterior al corte queda fuera, sin reconstruir una versión anterior. Para puntuar faltan la vinculación exacta con el presupuesto adjudicado y la validación de la previsión, impuestos, alcance y cadencia, además de reconciliar todas las líneas fijadas (`BudgetLineInventory`, no solo las diez desviaciones destacadas). Excluir una hoja o partida no convierte el importe restante en oficial.
- **Entregables y Contrato v1:** quedan sin conectar hasta que existan la matriz y el registro de aceptación, y una revisión EPC autorizada. No se deducen de cronogramas, ofertas, oráculos de prueba o recuentos de cláusulas.

El caso PostgreSQL `test_selected_budget_observations_do_not_grant_b10_authority_in_either_writer` verifica que el 6% de una comparación sintética seleccionada vía HTTP no se convierte en nota, que los dos escritores y el endpoint conservan el compuesto v0 y que otro tenant no obtiene el proyecto. La identidad HTTP de prueba no valida Clerk, y no se registra ninguna aprobación. Las pruebas positivas de fórmula usan autoridad sintética en el puerto y no sustituyen la aceptación Gate 0 con fuentes autorizadas ni prueban un disparo automático al cambiar una fuente.

`apps/api/scripts/verify_b10_source_fixtures.py` valida los seis casos sintéticos con los componentes OpenAPI exactos de integración fijados en el fixture. Para validar otro descendiente disponible en el clon, usar `--deadlines-sha` y `--budget-sha` con el SHA completo. El script no publica ni descarga nada.
