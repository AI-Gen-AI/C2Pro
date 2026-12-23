# WBS con modelo: revisión preliminar (ADR-037)

La vía determinista sigue disponible. `WBS_LIVE_MODEL_ENABLED` se entrega apagada. La vía con modelo solo aparece si la aplicación la habilita y tiene una credencial de Anthropic configurada. No se habilita por instalar el código ni por arrancar un entorno de pruebas.

## Propuesta y revisión

- `GET /api/v1/projects/{project_id}/wbs-proposals/providers` anuncia los proveedores disponibles en el proyecto. Ambos usan `POST /wbs-proposals/preview`. El modo con modelo exige un `request_id` por intento; volver a consultar el mismo intento no envía otra llamada al proveedor.
- La entrada de la propuesta es el tipo de proyecto, las filas de alcance validadas del cronograma y del presupuesto aprobados y el máximo de niveles. Al modelo llegan números locales, no referencias de archivo, identificadores del tenant/proyecto, importes ni credenciales. El servidor reconstruye las referencias y rechaza nodos o fuentes inválidos.
- Las llamadas de propuesta y del Reviewer pasan por el nodo N2 y después por Presidio con NER obligatorio. Si falta el modelo lingüístico local o falla el análisis, no se envía nada. El entorno debe traer ese modelo instalado; no se descarga al revisar. Solo el texto anonimizado llega al proveedor. No hay cache, herramientas ni reintentos automáticos del proveedor.
- Antes de enviar se reserva un límite en la contabilidad de IA del tenant. Se guarda el coste confirmado o se mantiene una reserva pendiente si no se puede confirmar. La operación queda identificada por proyecto en el registro (`wbs:initial:<project_id>` o `wbs:review:<project_id>`); no se guardan prompts allí.
- La vista previa se vincula al proyecto, tenant, actor, entradas vigentes y digest. Las respuestas válidas se conservan como eventos de vista previa del proyecto. No crean nodos operativos. La persona acepta, edita o descarta cada nodo; el servidor exige todas las decisiones y como máximo crea un candidato `DRAFT`. Presentar y aprobar la WBS siguen en el flujo gobernado de ADR-029/030.
- `POST /api/v1/projects/{project_id}/wbs-intelligence/review` conecta el Reviewer a un borrador, una importación preparada o una línea base para revisión. Devuelve el ID del análisis para consultar sus sugerencias en las rutas existentes. No aplica decisiones. La UI de esta entrega da acceso a la propuesta inicial, no añade un nuevo botón para la revisión de un árbol existente.

La prueba de esta entrega usa fuentes sintéticas y sustituye el transporte del proveedor. Incluye PostgreSQL para comprobar creación de borradores y contabilidad; no demuestra una llamada comercial real ni autoriza activar la función. La combinación de un árbol importado y una propuesta en un mismo borrador queda para otra entrega.
