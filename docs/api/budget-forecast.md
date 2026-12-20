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

- **XLSX:** tabla de partidas, una revisión completa. Use `Código` o `Partida`, `Importe` o `Importe previsto`, `Moneda` (por ejemplo, `EUR`), y `Descripción` opcional. También se admite una moneda explícita en la cabecera del importe, como `Importe (EUR)`. No incluya escenarios alternativos en hojas visibles. Se leen las tablas reconocidas de las hojas visibles; se omiten resúmenes sin tabla reconocida, hojas ocultas y subtotales identificables. Use códigos únicos y el mismo código para la misma partida. Si un código lleva ceros a la izquierda debe guardarse como texto. Los importes de las partidas deben estar materializados como valores, no fórmulas. Se rechazan importes ambiguos, monedas ausentes o contradictorias y códigos duplicados.
- **BC3 ya parseado:** el trabajador de documentos conserva los importes extendidos de las partidas que devuelve el adaptador BC3 existente, junto a la revisión y el hash. Se requiere que el resultado tenga un código, un total de partida y una moneda explícita. No se toma el precio unitario como total. Si la revisión no tiene filas parseadas utilizables, el `PUT` devuelve `409` con `detail.code = "bc3_parsed_lines_not_available"`. Los BC3 procesados antes de esta migración no se rellenan automáticamente; deben pasar de nuevo por una instancia con el adaptador BC3 disponible. No se incluye ni se valida un nuevo parser de BC3 en bruto.
- `403`: la selección requiere edición. `404`: proyecto o revisión fuera de alcance, inexistente o no de tipo presupuesto. `409`: fuente no utilizable; `detail.code` identifica la causa y `detail.locator` indica la celda o posición cuando se conoce. Ningún rechazo sustituye la fuente anterior.

## Leer el resumen

`GET /api/v1/projects/{project_id}/budget/summary` usa autenticación y devuelve:

| Campo | Significado |
| --- | --- |
| `project_id` | Proyecto del usuario autenticado. |
| `status` | `comparable`, `not_comparable` o `incomplete`. |
| `reason` | `null`, `currency_mismatch`, `mixed_currencies`, `missing_contracted` o `missing_forecast`. |
| `contracted`, `forecast` | `source` (`document_id`, `revision_id`, `file`, `format`), `line_count`, `total` y `totals_by_currency`. Un total se representa como `{amount, currency}`. Si ese lado falta, es `null`; si contiene varias monedas, `total` es `null` y los subtotales se conservan por moneda. |
| `deviation` | `{amount, currency, percentage}`, o `null` si no se puede calcular. |
| `top_deviations` | Hasta diez partidas con cambio, ordenadas por el valor absoluto de su desviación (desempate por código). Cada una incluye `item_code`, `description`, `contracted`, `forecast`, `deviation`, `contracted_evidence` y `forecast_evidence`. |

La desviación se calcula como **previsión − contratado**. Un importe positivo indica sobrecoste. El porcentaje se calcula sobre el contratado y se redondea a dos decimales; si el contratado es cero, `percentage` es `null`. Sólo cuando ambas versiones completas son comparables se usa cero para calcular el cambio de una partida que existe en una sola de ellas; el lado sin partida y su evidencia son `null`. Los números decimales se serializan como cadenas, sin usar aritmética binaria de coma flotante para la comparación.

La evidencia XLSX de cada lado incluye archivo, documento y revisión, `sheet`, `cell` y `locator`, por ejemplo `Partidas!D2`. BC3 devuelve el localizador nativo `BC3:partida:<código>` y `sheet` y `cell` a `null` porque no es una hoja de cálculo.

**Sin cambio de divisa.** Por ejemplo, contratado `100 EUR` y previsión `150 USD` producen `status: "not_comparable"`, `reason: "currency_mismatch"`, ambos importes originales, `deviation: null` y `top_deviations: []`. Varias monedas dentro de una fuente producen `mixed_currencies`. No hay una clasificación común de importes en divisas distintas.

Orval: `getProjectBudgetForecastSummary`, `useGetProjectBudgetForecastSummary` y `useSelectProjectBudgetForecastSource` en el módulo `budget`. La API de presupuesto antigua permanece sin cambios.
