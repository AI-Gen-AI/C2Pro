# Presupuesto: contratado frente a previsión

El presupuesto contratado es la base de comparación. La previsión es el coste total actualizado de las mismas partidas, no el importe comprometido ni el coste real. Compras queda fuera de este contrato.

## Seleccionar las fuentes

`PUT /api/v1/projects/{project_id}/budget/sources/{role}`, donde `role` es `contracted` o `forecast`.

```json
{
  "document_id": "<uuid del documento de tipo budget>",
  "revision_id": "<uuid de la revisión inmutable>"
}
```

Un editor activo selecciona cada fuente por separado. Primero se carga el documento en el registro del proyecto (`budget`), bien como otro XLSX, bien como una nueva revisión de un documento. `GET /api/v1/documents/{document_id}/revisions` enumera las revisiones. Subir un archivo o revisar un documento no cambia por sí solo las fuentes seleccionadas en Presupuesto: seleccionar una previsión nueva nunca cambia el contratado. Este `PUT` no aprueba la revisión para otros módulos y no recibe importes escritos a mano. Devuelve el resumen actualizado.

- **XLSX:** tabla de partidas, una revisión completa. Use `Código` o `Partida`, `Importe` o `Importe previsto`, `Moneda` (por ejemplo, `EUR`), y `Descripción` opcional. Una tabla BoQ puede usar `WBS code` como código de partida solo si no incluye una columna habitual de código o partida. `Total (EUR)` se admite como importe extendido; el precio unitario no sustituye al total. Una celda de código vacía no se completa con el valor de otra columna. También se admite una moneda explícita en la cabecera del importe, como `Importe (EUR)`. No incluya escenarios alternativos en hojas visibles. Se leen las tablas reconocidas de las hojas visibles. Las hojas ocultas o sin tabla reconocible se enumeran con su motivo. Los subtotales identificables no cuentan como partidas ni se suman dos veces. Si hay un posible importe en la columna de importes antes de los encabezados, se indica su celda para revisión. Use códigos únicos y el mismo código para la misma partida. Si un código lleva ceros a la izquierda debe guardarse como texto. Los importes de las partidas deben estar materializados como valores, no fórmulas. Los importes ambiguos, monedas ausentes o contradictorias y códigos duplicados se excluyen y se detallan. Si no queda ninguna partida utilizable, se conserva la revisión elegida y se explica qué corregir.
- **BC3 ya parseado:** el trabajador de documentos conserva los importes extendidos de las partidas que devuelve el adaptador BC3 existente, junto a la revisión y el hash. Se requiere que el resultado tenga un código, un total de partida y una moneda explícita. No se toma el precio unitario como total. Si la revisión no tiene filas parseadas utilizables, el `PUT` devuelve `409` con `detail.code = "bc3_parsed_lines_not_available"`. Los BC3 procesados antes de esta migración no se rellenan automáticamente; deben pasar de nuevo por una instancia con el adaptador BC3 disponible. No se incluye ni se valida un nuevo parser de BC3 en bruto.
- `403`: la selección requiere edición. `404`: proyecto o revisión fuera de alcance, inexistente o no de tipo presupuesto. `409`: fuente no utilizable; `detail.code` identifica la causa y `detail.locator` indica la celda o posición cuando se conoce. Ningún rechazo sustituye la fuente anterior.

## Leer el resumen

`GET /api/v1/projects/{project_id}/budget/summary` usa autenticación y devuelve:

| Campo | Significado |
| --- | --- |
| `project_id` | Proyecto del usuario autenticado. |
| `status` | `comparable`, `partial` o `not_comparable`. |
| `reason` | `null`, `currency_mismatch`, `mixed_currencies`, `missing_contracted`, `missing_forecast`, `missing_both_sources`, `no_contracted_total`, `no_forecast_total`, `no_source_totals` o `excluded_rows_or_sheets`. `reason_text` dice en español qué hacer. |
| `contracted`, `forecast` | `source` (`document_id`, `revision_id`, `file`, `format`), `line_count`, `total`, `totals_by_currency`, `is_partial` y `exclusions`. Un total se representa como `{amount, currency}`. Si ese lado falta, es `null`. Si es parcial, no hay importes utilizables o contiene varias monedas, `total` es `null`; `totals_by_currency` conserva solo los subtotales de las partidas incluidas. Cada exclusión indica `scope` (`sheet` o `row`), `sheet`, `locator`, `item_code` (si se conoce), `reason` y `reason_text`. |
| `deviation` | `{amount, currency, percentage}`, o `null` si no se puede calcular. |
| `top_deviations` | Hasta diez partidas con cambio, ordenadas por el valor absoluto de su desviación (desempate por código). Cada una incluye `item_code`, `description`, `contracted`, `forecast`, `deviation`, `contracted_evidence` y `forecast_evidence`. |

La desviación se calcula como **previsión − contratado**. Un importe positivo indica sobrecoste. El porcentaje se calcula sobre el contratado y se redondea a dos decimales; si el contratado es cero, `percentage` es `null`. Sólo cuando ambas versiones completas son comparables se usa cero para calcular el cambio de una partida que existe en una sola de ellas; el lado sin partida y su evidencia son `null`. Los números decimales se serializan como cadenas, sin usar aritmética binaria de coma flotante para la comparación.

La evidencia XLSX de cada lado incluye archivo, documento y revisión, `sheet`, `cell` y `locator`, por ejemplo `Partidas!D2`. BC3 devuelve el localizador nativo `BC3:partida:<código>` y `sheet` y `cell` a `null` porque no es una hoja de cálculo.

**Cobertura.** Si se excluyen hojas o partidas y las dos fuentes permiten subtotales en la misma moneda, el estado es `partial`, sin desviación ni ranking. Si falta una fuente o un total utilizable, o no se pueden comparar las monedas, el estado es `not_comparable`. Cada fuente seleccionada tiene `is_partial: true` si se excluyó alguna hoja o partida, aunque la comparación global sea `not_comparable`. Las exclusiones se conservan en ambos casos.

**Sin cambio de divisa.** Por ejemplo, contratado `100 EUR` y previsión `150 USD` producen `status: "not_comparable"`, `reason: "currency_mismatch"`, ambos importes originales, `deviation: null` y `top_deviations: []`. Varias monedas dentro de una fuente producen `mixed_currencies`. No hay una clasificación común de importes en divisas distintas.

Orval: `getProjectBudgetForecastSummary`, `useGetProjectBudgetForecastSummary` y `useSelectProjectBudgetForecastSource` en el módulo `budget`. La API de presupuesto antigua permanece sin cambios.
