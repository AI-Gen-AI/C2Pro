# C2Pro: inventario de dependencias para enero de 2027

Corte: 26/12/2026, `integration/journey-v1` en `a30096e2b4f0342e71218f0abb659ed76968e898`, tras [#1493](https://github.com/AI-Gen-AI/C2Pro/pull/1493). Las 15 PR del bloque b están cerradas sin fusionar. El gráfico vigente de dependencias prevalece sobre sus diffs antiguos. No reaplicar el lote ni modificar umbrales. Los asuntos de seguridad que ya entraron con #1493 no se duplican.

## Qué queda por revisar

| PR del bloque b | Propuesta | Estado en integración y decisión para enero |
|---|---|---|
| [#933](https://github.com/AI-Gen-AI/C2Pro/pull/933) | Next 16.3.6 → 16.3.8 | Superada: 16.4.1 ya instalada y bloqueada. |
| [#1005](https://github.com/AI-Gen-AI/C2Pro/pull/1005) | phonenumbers 8.13.55 → 9.0.41 | Sigue en 8.13.55. Lote separado con casos sintéticos de normalización y anonimización (ES e internacional); revisar compatibilidad con Presidio. |
| [#1006](https://github.com/AI-Gen-AI/C2Pro/pull/1006) | blis 0.7.11 → 1.3.3 | Sigue en 0.7.11. Evaluar junto con thinc, spaCy y su modelo; no subir por separado. |
| [#1007](https://github.com/AI-Gen-AI/C2Pro/pull/1007) | thinc 8.2.5 → 9.1.1 | Sigue en 8.2.5. Evaluar el conjunto NLP con ruedas Linux y regresión NER y de redacción en español. |
| [#1008](https://github.com/AI-Gen-AI/C2Pro/pull/1008) | anthropic 0.125.0 → 1.13.0 | Sigue en 0.125.0 y `requirements.txt` excluye 1.x. Migración aislada solo tras revisar contrato de mensajes, streaming, herramientas y Anthropic/LangChain con dobles. |
| [#1118](https://github.com/AI-Gen-AI/C2Pro/pull/1118) | langgraph-checkpoint-postgres 3.1.2 → 3.1.3 | Sigue en 3.1.2 exacto. Separar: `checkpoint_bootstrap.py`, migración de base de ensayo y guardado/reanudación contra PostgreSQL. |
| [#1393](https://github.com/AI-Gen-AI/C2Pro/pull/1393) | Orval 8.21.0 → 8.22.0 | Lock en 8.21.0. Candidato pequeño con regeneración, paridad OpenAPI, tipado, pruebas y snapshot del diff generado. |
| [#1394](https://github.com/AI-Gen-AI/C2Pro/pull/1394) | Zod 4.4.3 → 4.6.6 | Ya en 4.6.6 en manifiesto y lock. No duplicar. |
| [#1395](https://github.com/AI-Gen-AI/C2Pro/pull/1395) | Vitest 4.1.10 → 4.1.11 | Lock en 4.1.10. Candidato pequeño; actualizar core y cobertura juntos, validar con Vite vigente y mismos umbrales. |
| [#1396](https://github.com/AI-Gen-AI/C2Pro/pull/1396) | Next 16.3.6 → 16.4.5 | 16.4.1 cubre parte del salto. Verificar el candidato vigente; instalar Next y configurador ESLint compatibles, ejecutar build, SSR y recorrido de la demo. |
| [#1413](https://github.com/AI-Gen-AI/C2Pro/pull/1413) | Actualización de Actions | Anexo de pines. No reaplicar el diff ni mezclar con runtime; verificar alcance, permisos, procedencia del pin y resultados de CI por grupo antes de cada cambio. |
| [#1418](https://github.com/AI-Gen-AI/C2Pro/pull/1418) | Vite 8.1.4 → 8.1.7 | Ya en 8.1.7 en manifiesto y lock. No duplicar. |
| [#1443](https://github.com/AI-Gen-AI/C2Pro/pull/1443) | Lote Python, 113 pines en constraints, 37 líneas de requisitos activos y 10 históricas | Anexo pin por pin. No usar el lote como actualización única; seleccionar solo grupos comprobables. No tocar `requirements-sprint1.txt` por arrastre. |
| [#1486](https://github.com/AI-Gen-AI/C2Pro/pull/1486) | Axios 1.18.1 → 1.22.0 | Ya resuelto a 1.22.0 con #1493. No duplicar. |
| [#1487](https://github.com/AI-Gen-AI/C2Pro/pull/1487) | openapi-typescript-codegen 0.31.0 → 0.32.0 | No figura en los manifiestos raíz/web ni en el lock del corte. No reincorporarlo para reproducir la PR antigua. |

## Orden propuesto para enero

1. **Pillow 13 como candidato de seguridad aislado**, sin desplazar las prioridades de demo del 26 al 31. Si se decide adelantarlo antes de enero, que sea una decisión de alcance. No esperar al lote de 113.
2. **Actualizaciones pequeñas comprobables**: Vitest con cobertura, Orval sin deriva de contrato, luego Next como PR propia. Las ya absorbidas no generan tickets de actualización.
3. **Runtime por familia**, después de revisar la composición: normalización telefónica, NER (blis/thinc/spaCy), Anthropic y checkpointer en grupos distintos. Evitar cambios en Excel de #1488 por arrastre y no reabrir #1446 salvo que se necesite el modo aditivo. Seleccionar otros candidatos Python según versiones y avisos vigentes, partiendo de lock limpio.
4. **Actions en PR separadas**, con el permiso específico de publicación que corresponda. No cambiar triggers, umbrales ni permisos de ejecución en un bump de pin.

## Plan de Pillow 13

- **Base y motivo.** Producción tiene `Pillow>=12.3.0` y `pillow==12.3.0` en constraints. La [publicación oficial 13.0.0](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html) documenta correcciones de seguridad e incompatibilidades. [PyPI 13.0.0](https://pypi.org/project/Pillow/13.0.0/) declara Python ≥3.11 y ofrece ruedas Linux para 3.11 y 3.12; encaja con Docker 3.11 y CI 3.11/3.12 al corte. Tres avisos del mantenedor (dos críticos y uno alto) incluyen el pin 12.3.0 y sitúan la primera versión corregida en 13.0.0: [GHSA-v9pv-5gc8-w2m6](https://github.com/python-pillow/Pillow/security/advisories/GHSA-v9pv-5gc8-w2m6), [GHSA-5x8w-8jj5-q52h](https://github.com/python-pillow/Pillow/security/advisories/GHSA-5x8w-8jj5-q52h) y [GHSA-8g5g-8vmr-9782](https://github.com/python-pillow/Pillow/security/advisories/GHSA-8g5g-8vmr-9782). Antes de abrir el cambio, confirmar la versión corregida vigente y si el piloto ejecuta el pin afectado. No usar archivos de prueba de explotación.
- **Compatibilidad.** Auditar OCR de PDF y adaptador Tesseract, informes PDF por ReportLab y conversiones de formatos. Revisar el guardado PNG de imágenes en modo `I`, conversiones `Image.fromarray` que cambien tipo, `get_child_images`, Exif `MakerNote` y APIs retiradas según las notas. No adaptar código sin un uso verificado. No juntar una migración de Python o de OCR con el pin.
- **Implementación.** Abrir PR dedicada, ajustar rango permitido con límite de major, actualizar solo el pin de Pillow con el procedimiento del repositorio, y revisar diferencias transitivas antes de aprobar. Verificar instalación en 3.11 y 3.12 con constraints, `pip check`, Docker de producción, Constraints Lock e Install Drift Guard; conservar sondeos de seguridad y CI vigentes.
- **Validación.** Comparar 12.3.0 y el candidato con archivos sintéticos: PDF de texto y PDF escaneado ES/EN, páginas rotadas, coordenadas OCR, JPEG/PNG y PDF ejecutivo; verificar texto, dimensiones, orden y número de páginas y el aspecto del PDF renderizado. Ejecutar las suites `test_ocr_geometry_coverage.py`, `test_jv1_a11_page_lineage.py` y `test_build_journey_pdf.py`. Si falla instalación, texto, geometría o informe, no desplegar; revertir el PR aislado en su caso con aprobación de cola y revisar el riesgo de dejar 12.3.0 antes de reabrir.
- **Precomprobación, no certificado del producto.** En Python 3.11.18 y 3.12.16 instalé Pillow 13.0.0 con ReportLab 4.5.1, PyMuPDF 1.28.0 y pytesseract 0.3.13, y `uv pip check` salió limpio en ambos. El flujo sintético ReportLab → rasterizar PDF → guardar/reabrir PNG y JPEG → reconocer texto con Tesseract pasó en ambos. No es el lock completo, ni prueba de geometría, ni verificación de Docker.

## Anexo: comparación mecánica con el corte

Una versión propuesta no es una recomendación automática. «Reconciliar» significa revisar el conjunto con notas de publicación y volver a resolver desde la base de enero. Los cambios ya incluidos no se vuelven a aplicar.

### #1413: acciones en el diff

| Acción | Pin de la PR | Comparación con los workflows del corte |
|---|---|---|
| `actions/dependency-review-action` | `bbc44d14a204704ccc493733616cd1e93a0321ec` | No coincide |
| `actions/download-artifact` | `9000827ccba6bdab643e8b6fd33ac0654aef8333` | No coincide |
| `actions/setup-node` | `8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce` | No coincide |
| `actions/setup-python` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` | No coincide |
| `actions/upload-artifact` | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` | No coincide |
| `astral-sh/setup-uv` | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` | No coincide |
| `github/codeql-action` | `536ab0cf61cdc964bbc218ac93b5274e7c297b2c` | No coincide |
| `google/osv-scanner-action` | `a2b667c3c1f146327c5e3ec33cc24173895ae77e` | No coincide |
| `marocchino/sticky-pull-request-comment` | `c3e6139e1aa911ef0265c0fbefdcf036f68acdfe` | No coincide |
| `pnpm/action-setup` | `73e46992e05b19abd31f2f3c20e0e7370d762115` | No coincide |

### #1443: pines Python

1 incluido · 112 reconciliar.

| Paquete | Antes en #1443 | Propuesto | Pin del corte | Estado |
|---|---|---|---|---|
| `alembic` | 1.20.0 | 1.20.1 | 1.20.0 | Reconciliar |
| `amqp` | 5.4.0 | 5.4.2 | 5.4.0 | Reconciliar |
| `annotated-doc` | 0.0.5 | 0.0.7 | 0.0.5 | Reconciliar |
| `anyio` | 4.15.1 | 4.16.0 | 4.15.1 | Reconciliar |
| `ast-serialize` | 0.11.2 | 0.13.1 | 0.11.2 | Reconciliar |
| `asyncpg` | 0.31.0 | 0.32.0 | 0.31.0 | Reconciliar |
| `bcrypt` | 5.0.0 | 5.1.0 | 5.0.0 | Reconciliar |
| `billiard` | 4.3.0 | 4.3.2 | 4.3.0 | Reconciliar |
| `boto3` | 1.43.64 | 1.45.3 | 1.43.64 | Reconciliar |
| `botocore` | 1.43.103 | 1.45.3 | 1.43.103 | Reconciliar |
| `celery` | 5.6.3 | 5.7.0 | 5.6.3 | Reconciliar |
| `certifi` | 2026.7.22 | 2026.11.20 | 2026.10.18 | Reconciliar |
| `charset-normalizer` | 3.5.1 | 3.5.3 | 3.5.1 | Reconciliar |
| `click` | 8.5.0 | 8.5.1 | 8.5.0 | Reconciliar |
| `click-repl` | 0.4.0 | 0.4.1 | 0.4.0 | Reconciliar |
| `cloudpathlib` | 0.16.0 | 0.26.0 | 0.16.0 | Reconciliar |
| `coverage` | 7.16.1 | 7.18.0 | 7.16.1 | Reconciliar |
| `cymem` | 2.0.13 | 2.0.16 | 2.0.13 | Reconciliar |
| `dnspython` | 2.8.0 | 2.9.2 | 2.9.2 | Incluido |
| `email-validator` | 2.3.0 | 2.4.0 | 2.3.0 | Reconciliar |
| `faker` | 40.36.0 | 40.83.0 | 40.36.0 | Reconciliar |
| `fastapi` | 0.141.1 | 0.168.3 | 0.141.1 | Reconciliar |
| `filelock` | 4.0.4 | 4.6.2 | 4.2.1 | Reconciliar |
| `graphql-core` | 3.2.12 | 3.3.2 | 3.2.12 | Reconciliar |
| `harfile` | 0.5.0 | 0.7.1 | 0.5.0 | Reconciliar |
| `httpcore2` | 2.13.1 | 2.18.1 | 2.13.1 | Reconciliar |
| `httptools` | 0.8.0 | 0.9.0 | 0.8.0 | Reconciliar |
| `httpx` | 0.28.1 | 0.29.0 | 0.28.1 | Reconciliar |
| `httpx2` | 2.13.1 | 2.18.1 | 2.13.1 | Reconciliar |
| `hypothesis` | 6.168.1 | 6.177.1 | 6.168.1 | Reconciliar |
| `hypothesis-graphql` | 0.13.2 | 0.13.7 | 0.13.2 | Reconciliar |
| `idna` | 3.20 | 3.22 | 3.20 | Reconciliar |
| `iniconfig` | 2.3.0 | 2.3.1 | 2.3.0 | Reconciliar |
| `jiter` | 0.17.0 | 0.21.0 | 0.17.0 | Reconciliar |
| `jsonpatch` | 1.33 | 1.49 | 1.33 | Reconciliar |
| `jsonpointer` | 3.1.1 | 3.12 | 3.1.1 | Reconciliar |
| `jsonschema-rs` | 0.57.1 | 0.66.1 | 0.57.1 | Reconciliar |
| `kombu` | 5.6.2 | 5.7.0 | 5.6.2 | Reconciliar |
| `langchain` | 1.3.14 | 1.7.0 | 1.3.14 | Reconciliar |
| `langchain-core` | 1.6.5 | 1.9.5 | 1.6.5 | Reconciliar |
| `langchain-protocol` | 0.0.19 | 0.0.22 | 0.0.19 | Reconciliar |
| `langgraph` | 1.2.10 | 1.3.4 | 1.2.10 | Reconciliar |
| `langgraph-checkpoint` | 4.2.0 | 4.4.1 | 4.2.0 | Reconciliar |
| `langgraph-checkpoint-postgres` | 3.1.2 | 3.3.0 | 3.1.2 | Reconciliar |
| `langgraph-prebuilt` | 1.1.0 | 1.1.3 | 1.1.0 | Reconciliar |
| `langgraph-sdk` | 0.4.5 | 0.4.17 | 0.4.5 | Reconciliar |
| `langsmith` | 0.14.1 | 0.18.0 | 0.14.1 | Reconciliar |
| `librt` | 0.15.0 | 0.17.0 | 0.15.0 | Reconciliar |
| `lxml` | 6.1.3 | 6.2.1 | 6.1.3 | Reconciliar |
| `markdown-it-py` | 4.2.0 | 4.4.0 | 4.2.0 | Reconciliar |
| `markupsafe` | 3.0.3 | 3.0.4 | 3.0.3 | Reconciliar |
| `multidict` | 7.0.0 | 7.3.0 | 7.0.0 | Reconciliar |
| `murmurhash` | 1.0.15 | 1.0.16 | 1.0.15 | Reconciliar |
| `mypy` | 2.3.0 | 2.5.0 | 2.3.0 | Reconciliar |
| `mypy-extensions` | 1.1.0 | 1.2.0 | 1.1.0 | Reconciliar |
| `orjson` | 3.12.0 | 3.13.0 | 3.12.0 | Reconciliar |
| `ormsgpack` | 1.12.2 | 1.13.1 | 1.12.2 | Reconciliar |
| `packaging` | 26.3 | 26.4 | 26.3 | Reconciliar |
| `pgvector` | 0.5.0 | 0.5.1 | 0.5.0 | Reconciliar |
| `pluggy` | 1.6.0 | 1.7.0 | 1.6.0 | Reconciliar |
| `postgrest` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `preshed` | 3.0.13 | 3.0.16 | 3.0.13 | Reconciliar |
| `presidio-analyzer` | 2.2.354 | 2.2.366 | 2.2.354 | Reconciliar |
| `presidio-anonymizer` | 2.2.354 | 2.2.366 | 2.2.354 | Reconciliar |
| `prometheus-client` | 0.26.0 | 0.27.0 | 0.26.0 | Reconciliar |
| `psycopg` | 3.3.6 | 3.3.10 | 3.3.6 | Reconciliar |
| `psycopg-binary` | 3.3.6 | 3.3.10 | 3.3.6 | Reconciliar |
| `psycopg-pool` | 3.3.3 | 3.3.4 | 3.3.3 | Reconciliar |
| `pycparser` | 3.0 | 3.12 | 3.0 | Reconciliar |
| `pydantic` | 2.13.5 | 2.14.4 | 2.13.5 | Reconciliar |
| `pydantic-core` | 2.46.5 | 2.50.5 | 2.46.5 | Reconciliar |
| `pydantic-settings` | 2.15.0 | 2.16.4 | 2.15.0 | Reconciliar |
| `pyjwt` | 2.15.0 | 2.15.1 | 2.15.0 | Reconciliar |
| `pyrate-limiter` | 4.5.0 | 4.6.0 | 4.5.0 | Reconciliar |
| `pytest` | 9.1.1 | 9.2.0 | 9.1.1 | Reconciliar |
| `pytest-asyncio` | 1.4.0 | 1.5.0 | 1.4.0 | Reconciliar |
| `pytest-benchmark` | 5.2.3 | 5.3.1 | 5.2.3 | Reconciliar |
| `python-dotenv` | 1.2.2 | 1.2.4 | 1.2.2 | Reconciliar |
| `python-multipart` | 0.0.32 | 0.0.36 | 0.0.32 | Reconciliar |
| `pyyaml` | 6.0.3 | 6.0.5 | 6.0.3 | Reconciliar |
| `realtime` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `regex` | 2026.9.10 | 2026.12.10 | 2026.9.10 | Reconciliar |
| `ruff` | 0.16.1 | 0.17.8 | 0.16.1 | Reconciliar |
| `s3transfer` | 0.19.2 | 0.19.4 | 0.19.2 | Reconciliar |
| `schemathesis` | 4.28.0 | 4.36.3 | 4.28.0 | Reconciliar |
| `setuptools` | 84.0.0 | 84.2.1 | 84.0.0 | Reconciliar |
| `spacy` | 3.7.2 | 3.8.21 | 3.7.2 | Reconciliar |
| `sqlalchemy` | 2.0.54 | 2.1.10 | 2.0.54 | Reconciliar |
| `starlette` | 1.7.0 | 1.10.0 | 1.7.0 | Reconciliar |
| `storage3` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `strenum` | 0.4.15 | 0.5.0 | 0.4.15 | Reconciliar |
| `supabase` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `supabase-auth` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `supabase-functions` | 2.31.0 | 2.34.3 | 2.31.0 | Reconciliar |
| `tenacity` | 9.1.4 | 9.2.1 | 9.1.4 | Reconciliar |
| `tldextract` | 5.3.2 | 5.4.0 | 5.3.2 | Reconciliar |
| `tomli` | 2.4.1 | 2.5.0 | 2.4.1 | Reconciliar |
| `tqdm` | 4.70.1 | 4.70.2 | 4.70.1 | Reconciliar |
| `truststore` | 0.10.4 | 0.10.5 | 0.10.4 | Reconciliar |
| `typer` | 0.9.4 | 0.29.4 | 0.9.4 | Reconciliar |
| `types-setuptools` | 84.0.0.20260812 | 84.2.0.20261204 | 84.0.0.20260812 | Reconciliar |
| `typing-inspection` | 0.4.4 | 0.4.5 | 0.4.4 | Reconciliar |
| `tzdata` | 2026.4 | 2026.6 | 2026.4 | Reconciliar |
| `tzlocal` | 5.4.4 | 5.4.5 | 5.4.4 | Reconciliar |
| `upstash-redis` | 1.7.0 | 1.10.0 | 1.7.0 | Reconciliar |
| `urllib3` | 2.8.0 | 2.8.1 | 2.8.0 | Reconciliar |
| `uvicorn` | 0.54.0 | 0.58.0 | 0.54.0 | Reconciliar |
| `uvloop` | 0.22.1 | 0.24.0 | 0.22.1 | Reconciliar |
| `wcwidth` | 0.9.1 | 0.9.6 | 0.9.1 | Reconciliar |
| `werkzeug` | 3.1.8 | 3.1.9 | 3.1.8 | Reconciliar |
| `wrapt` | 2.4.1 | 2.5.2 | 2.4.1 | Reconciliar |
| `xxhash` | 4.0.1 | 4.1.0 | 4.0.1 | Reconciliar |
| `zstandard` | 0.25.0 | 0.26.0 | 0.25.0 | Reconciliar |

## Seguimiento de avisos sin arreglo publicado

- **Pillow 13.1.0.** [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) (desbordamiento entero en los operadores `DIV_I` y `MOD_I` de `ImageMath`, que hace caer el proceso) afecta a todo lo anterior a la 13.1.0, y esa versión aún no está publicada: PyPI sigue con la 13.0.0 como última (16/10/2026). La subida a 13.0.0 retira los avisos que sí afectaban a la 12.3.0 y no empeora este. En el uso actual no es alcanzable: no hay llamadas a `ImageMath` en `apps/api` ni en `scripts`, y los formatos admitidos (.pdf, .docx, .xlsx, .bc3, .csv, .json) no incluyen imágenes ni TIFF; Pillow solo recibe el PNG que genera PyMuPDF al rasterizar y lo que usa ReportLab. Cuando se publique la 13.1.0, subir el rango con el mismo procedimiento y repetir las pruebas benignas de OCR e informe.
- **orjson.** PYSEC-2026-4403, -4404, -4405 y -4406 no tienen versión corregida. El lock fija la 3.12.0; pip-audit, que audita `requirements.txt` sin constraints, resuelve la 3.13.0 y por eso los muestra. No hay uso directo de orjson en el código: llega como dependencia. Esperar a una versión corregida antes de mover el pin.
- **langgraph-checkpoint-postgres.** CVE-2026-115883, corregido en la 3.1.3; ya figura en el orden propuesto como cambio separado, por el reencadenado del checkpointer.
