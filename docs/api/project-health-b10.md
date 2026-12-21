# Salud B10 (ADR-036)

`GET /api/v1/projects/{project_id}/health` añade `b10` junto al vector anterior. B10 no participa en `dimensions`, `composite_score`, `composite_band`, `composite_trend` ni `risk_coverage` de v0. Los snapshots guardan el informe y sus fuentes en el JSON existente. Un snapshot anterior a B10 sigue siendo legible y no adquiere una puntuación histórica nueva. En la vista actual, una previsión ya vencida no conserva la nota del snapshot; el snapshot original no cambia.

Cada tarjeta tiene `score` (0–100 o `null`), `band`, `reason_code`, `reason_text`, `inputs`, `caps_applied`, `confidence` y `formula_version`. `no_data` no equivale a cero. Los importes y ratios son cadenas decimales, sin conversión de divisa; `0.10` significa 10 %. `*_days` cuenta días naturales. El corte `cutoff` está en UTC. Las referencias de auditoría incluyen `revision_id`, `locator` y el momento en que la fuente podía consultarse.

| Dimensión | Fuente requerida en su puerto | Qué no acredita la fuente por sí sola |
| --- | --- | --- |
| Plazo | Fechas contractuales de #1437, línea base temporal aprobada, vínculo de todos los hitos y previsión validada o fecha real documentada | La propuesta de #1437 y el estado manual no prueban la aprobación ni una fecha real. El vínculo del cronograma debe aportar la revisión y su localizador. |
| Coste | Resumen de #1442, presupuesto adjudicado aprobado, previsión vigente, alcance reconciliado e impuestos comparables | `comparable` en #1442 no prueba la aprobación o el criterio de impuestos; `partial` aporta exclusiones pero nunca una nota. |
| Entregables | Matriz contractual, registro de aceptación, vínculos y fechas verificables | Un documento enviado no acredita aceptación; una actividad de WBS no fija una fecha contractual. |
| Contrato v1 | Revisión aprobada y evidencia por control del catálogo EPC versionado, con criticidad fijada | Una cláusula repetida no suma; un hallazgo pendiente o la ausencia de hallazgos no prueba conformidad. |

La autoridad y la vigencia de los datos se resuelven en cada adaptador del puerto. No se promueven documentos por el mero hecho de haber sido cargados o procesados. Los puertos de prueba reconstruyen la forma de #1437 (`b9437fa3`) y #1442 (`29db222a`) con datos sintéticos y agregan autoridad sintética explícita donde hace falta. No sustituyen la prueba Gate 0 con los adaptadores conectados. Hasta entonces, el backend devuelve motivos accionables para las fuentes no conectadas y no presenta puntuaciones de ejemplo como reales.
