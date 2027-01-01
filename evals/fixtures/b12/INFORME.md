# B12 | Contratos EPC en inglés

Rama `feat/jv1-english-documents`, desde `integration/journey-v1` (`47a158192612ef9b57517270074858a2b000eae7`). Sin cambios en la rama de Alertas ni en la PR #1437.

## Qué ya funcionaba

- El PDF nativo conservaba en inglés las 12 cláusulas numeradas y los localizadores de página. Tesseract leyó las dos páginas de la versión sin capa de texto. La lectura de cláusulas y la regla determinista de penalizaciones leen el 0,2 % diario y el tope del 15 %; la misma cláusula en español devuelve los mismos valores.
- N4 verificaba la cita inglesa de la cláusula 8 en la página 2 y rechazaba una traducción como cita literal. El panel de revisión en español conserva la cita inglesa y separa el análisis en español.
- Coherencia ya reconocía la fecha de finalización contractual en inglés y comparaba esa fecha con la observada en el cronograma.

## Qué se corrigió

- PDF y DOCX emiten una observación de idioma (`en`, `es` o `und`) en la cobertura de extracción que se guarda por revisión. No cambia el texto ni elige qué revisar; cuando hay poco texto o no predomina un idioma reconocido, se abstiene. La imagen de la API declara de forma explícita ambos paquetes OCR, `eng` y `spa`. La prueba raster ejecuta Tesseract de verdad con `eng` y conserva la página de la cita.
- El prompt global de N4 separa las explicaciones en español de las citas y referencias en el idioma original. Se cambió su versión para separar ejecuciones previas de las nuevas. Con una respuesta de modelo de prueba, la ruta real de proyección y verificación conservó la cita inglesa con su página y mantuvo el hallazgo como propuesta.
- La extracción ya no se lleva la puntuación final como parte del importe ni atribuye a una cláusula de reembolso en USD el total de otra cláusula expresado en EUR. La tríada de prueba usa un PDF y dos XLSX que pasan por sus parsers reales: EUR 1.200.000 de contrato frente a EUR 1.500.000 de presupuesto, sin sumar el reembolso de USD 25.000; cambiar el presupuesto a USD impide comparar sin base de conversión. El cronograma cierra 15 días más tarde, como desvío provisional, no como incumplimiento confirmado.

## Qué queda

- En [la PR #1437](https://github.com/AI-Gen-AI/C2Pro/pull/1437), comprobada aparte en `cd95744998401fdcee7a865da37c56b4891eeae2`, salen el ordinal británico, la fecha mes-día con obligación expresa y el plazo relativo sin resolver, con cita y página. Una declaración autónoma de fecha contractual de finalización no produce alerta en ese commit porque no contiene otro marcador de obligación. Es el único fallo esperado de esa pasada; la prueba queda en B12. La rama B12 no incorpora la PR y no sustituye al extractor de G1.
- La detección de idioma es una observación de texto EN/ES, no una garantía para documentos bilingües, otros idiomas o escaneos difíciles. No convierte el OCR en fuente verificada ni hace un backfill de revisiones ya cargadas.
- El modo solicitado `C2PRO_AI_MOCK=1` bloquea por diseño las llamadas del N4 gobernado a un proveedor real. Se comprobaron los prompts, la proyección de una propuesta, el verificador de citas real, los parsers y el panel web con datos controlados. No se certifica la cobertura semántica de un modelo real, ni se ha hecho una única prueba navegador → carga → proveedor real → navegador, ni un despliegue.

## Evidencia de las pruebas

- Rojo antes de corregir: 4 fallos y 2 pases sobre el EPC sintético inicial. Fallaban el idioma en PDF nativo y OCR, la instrucción del prompt sobre traducción y el total en EUR. Tras las correcciones, la pasada de regresión de backend con `C2PRO_AI_MOCK=1` dio **799 pases y 4 saltos**. Los cuatro saltos son los casos de la dependencia #1437, ausente en esta rama.
- En una copia local con el código de la #1437 al SHA indicado y el cambio B12 encima: **33 pases y 1 fallo esperado**. Se incluye la prueba de persistencia en PostgreSQL de G1. No se hizo push ni merge.
- `cd apps/api && C2PRO_AI_MOCK=1 pytest` sí se ejecutó, pero la suite global se detuvo en colección, con los mismos cinco errores en la base sin cambios: cuatro módulos no pueden importar `evals.review_engine` y el contrato Schemathesis de WBS/Procurement no selecciona ninguna operación. No se da la suite global por aprobada.
- Vitest: **115 pruebas** del panel de revisión, incluida la regresión B12 que usa el mismo texto del fixture. ESLint, typecheck web y Ruff de los ficheros Python tocados pasaron. No se cambió ningún `data-testid`.

`epc-en.json` contiene el contrato sintético, el presupuesto y la fecha del cronograma. Las pruebas crean PDF nativo, PDF rasterizado, DOCX y XLSX a partir de esos datos; no hay documentos reales.

### Repetir

Desde la raíz del repo, con las dependencias fijadas del API y Tesseract con `eng`:

```sh
cd apps/api
C2PRO_AI_MOCK=1 pytest \
  tests/unit/documents tests/unit/core/ai/review \
  tests/unit/analysis/test_n4_global_review.py \
  tests/unit/analysis/test_v4_n4_compact_response.py \
  tests/unit/core/tasks/test_ingestion_contract_totals.py \
  tests/unit/core/tasks/test_ingestion_contract_clause_reading.py \
  tests/unit/core/tasks/test_c3a_revision_scoped_ingestion.py \
  tests/coherence/test_p1_triad_advisories.py
```

Para repetir la comprobación de la #1437, aplica B12 en una copia local del SHA de G1 y ejecuta `tests/unit/documents/test_b12_english_epc.py`, `tests/unit/alerts/test_contract_deadline.py` y `tests/integration/alerts/test_contract_deadline_pg.py` con `C2PRO_AI_MOCK=1`; la última necesita `C2PRO_DEADLINES_TEST_DSN` apuntando a un PostgreSQL de pruebas local y desechable. Para la UI, desde `apps/web`: `pnpm exec vitest run components/features/review/ReviewFindingsPanel.test.tsx`.
