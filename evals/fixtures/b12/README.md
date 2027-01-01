# B12: contrato EPC sintético en inglés

`epc-en-10-pages.pdf` es un contrato ficticio de diez páginas. Las partes, la obra y el texto son inventados. No contiene documentos ni datos reales.

| Evidencia | Página | Resultado esperado |
|---|---:|---|
| Precio del contrato | 2 | EUR 1.200.000,00 |
| Reembolso de aduanas separado | 3 | USD 25.000,00, no se suma al precio |
| Finalización contractual | 7 | 30 de junio de 2027 |
| Penalización de demora | 8 | 0,2 % diario con tope del 15 % |

El contrato en PDF, los presupuestos XLSX de prueba y el cronograma XLSX pasan por sus lectores reales. Un presupuesto de EUR 1.500.000 produce una diferencia de EUR 300.000. Si el presupuesto está en USD, no se compara sin una base de conversión. El cronograma prevé terminar 15 días después, como desvío provisional, no como incumplimiento confirmado. Las pruebas también comprueban las citas originales por página y leen las diez páginas rasterizadas con Tesseract (`eng`). Las fechas se comprueban como evidencia de B12; el comportamiento de alertas de G1 se valida por separado en #1437.

Para regenerar el PDF, ejecuta `python evals/fixtures/b12/generate_epc_en_10_pages.py` desde la raíz con la versión de ReportLab fijada por el API.

Para repetir las pruebas, instala las dependencias del API y Tesseract con el paquete `eng`, y ejecuta desde `apps/api`:

```sh
C2PRO_AI_MOCK=1 python -m pytest \
  tests/unit/documents/test_b12_english_epc.py \
  tests/integration/document_flow/test_b12_english_epc_ocr.py -q
```

`epc-en.json` conserva el ejemplo corto original. `INFORME.md` es el informe histórico de la primera entrega B12.
