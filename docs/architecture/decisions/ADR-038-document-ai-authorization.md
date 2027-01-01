# ADR-038: Autorización por proyecto y tratamiento del proveedor para la IA documental

**Estado:** Decisión de producto aprobada el 26/12/2026. Revisión técnica de G5 pendiente. No acredita despliegue ni habilita cuentas o proyectos reales.

**Alcance:** Salidas de IA documental de Journey v1: clasificación N3 si invoca IA, análisis N4 (ventanas, revisión global y ruta heredada), embeddings y respuestas RAG, y telemetría de los flujos documentales.

## Contexto

La anonimización N2 es defensa en profundidad: reduce los datos sensibles expuestos, pero no garantiza que un documento esté libre de ellos y no concede permiso de envío. Para enviar contenido documental real se requieren dos condiciones: autorización expresa del cliente para el proyecto y un contrato de tratamiento de datos (DPA) con el proveedor, acreditado para la cuenta y la ruta efectivas. El ADR no determina por sí solo la base jurídica aplicable ni sustituye la revisión de privacidad.

## Decisión

1. **Consentimiento explícito, por proyecto y revocable.** Solo un administrador activo asignado al proyecto activa o revoca este permiso. Se auditan actor, momento, razón y referencia interna a la autorización, sin texto contractual ni credenciales. En el momento del envío, el servidor consulta el último evento y comprueba que la evidencia de autorización esté vigente, no revocada y corresponda al mismo tenant y proyecto. Un UUID válido, un permiso de otro proyecto, HITL o la autoridad técnica de procesamiento no sustituyen el consentimiento. Una revocación confirmada impide nuevos envíos; no recupera los ya entregados.
2. **Puerta común en el punto de salida.** API y worker usan la puerta común antes del envío, incluidos reintentos y continuaciones que transmitan contenido. Cuando corresponda, la proyección N2 queda vinculada a la revisión real del documento. La puerta comprueba el destinatario, endpoint, modelo y cuenta, y exige evidencia operativa vigente de no entrenamiento y de retención mínima verificada o nula. La política pública, una clave configurada y `store: false` no constituyen por sí solos esa evidencia. No se habilita nada automáticamente al migrar.
3. **Fallo cerrado.** Si falta contexto, revisión verificable cuando corresponda, autorización o atestación del destino, no sale contenido. No se vuelve al texto original, no se deriva el contenido a un proveedor alternativo ni se presenta como terminado un análisis que no se ejecutó. Si el flujo lo admite, queda disponible el procedimiento local o la revisión manual.
4. **Excepción sintética acotada.** Solo aplica a revisiones sintéticas verificadas por el servidor contra el inventario controlado por el operador, con prueba de origen requerida por la ruta. No basta un nombre, una bandera, una consulta libre ni el entorno de pruebas. No se relajan los límites de destino ni los controles técnicos.

## Inventario de salidas

| Salida | Disposición |
| --- | --- |
| IA documental N3 y N4 | Puerta común y proyección N2 de la revisión fijada. Las rutas sin destino habilitado no envían. |
| Embeddings RAG y recuperación | Los embeddings externos exigen el mismo consentimiento y atestación de su ruta. La ingesta admite la excepción sintética verificada; no se aplica a preguntas o búsquedas de texto libre. Los embeddings locales no tienen salida de red. |
| Respuestas RAG | La generación externa requiere autorización y atestación separada para su destino. Si no procede, solo puede usarse la respuesta extractiva local. |
| OCR externo | Transporte externo cerrado. El OCR local permanece disponible. |
| Webhooks, correo y telemetría | Texto fijo y metadatos tipados cuando corresponda. No se exporta texto contractual, nombres de archivos, prompts ni respuestas mediante estas vías. |
| LangSmith | Apagado por defecto. El trazado nativo del grafo documental no recibe entradas, salidas ni contexto heredado del grafo, incluso si se habilita el trazado en el entorno. La instrumentación explícita, si se activa, solo exporta metadatos tipados. Así se evita la serialización externa de esos objetos documentales por LangSmith, incluidas las rutas que usan `orjson`; no es una afirmación sobre otros serializadores. |

El [inventario de la implementación](https://github.com/AI-Gen-AI/C2Pro/blob/73ac12c17c7b6bac610b015ca984130320baeb97/docs%2Farchitecture%2Fdocument-egress-inventory.md) asocia cada ruta identificada con su control y su prueba. La [PR de implementación #1491](https://github.com/AI-Gen-AI/C2Pro/pull/1491) se revisa y valida por separado. Una prueba interceptada no acredita que una cuenta o un piloto estén habilitados.

## Política por defecto del proveedor y verificación de la cuenta

Según la [documentación de datos de la API de OpenAI](https://developers.openai.com/api/docs/guides/your-data), para los endpoints de API considerados los datos no se usan para entrenar por defecto. Los registros de supervisión de abusos tienen una retención limitada por defecto, sujeta a las excepciones que indica el proveedor. **Pendiente de verificar en la cuenta.** La documentación pública no prueba el DPA aplicable, la ausencia de una opción de compartición activada, la configuración efectiva de la organización y el proyecto de API ni la retención de la cuenta, del modelo y del endpoint usados. Otras rutas o proveedores requieren su propia verificación; no heredan la de OpenAI.

**Registro y vigencia de la atestación del destino.** El operador registra la atestación en el inventario operativo de destinos: su identidad como operador responsable, la huella SHA-256 de la credencial de la cuenta efectiva (nunca la credencial en claro), la referencia al DPA, la fecha de verificación y la fecha de caducidad. La atestación vincula estos datos al proveedor, endpoint y modelos cubiertos, y a la evidencia de no entrenamiento y de retención efectiva.

El operador la revalida antes del vencimiento y de volver a autorizar una ruta si cambian la cuenta o credencial, el proveedor, el endpoint, los modelos cubiertos, el DPA o las condiciones de tratamiento. La revalidación vuelve a comprobar la evidencia y registra nueva fecha de verificación y caducidad; no hay renovación por silencio. Si no está vigente o no coincide con el destino efectivo, la puerta deniega el envío hasta que se registre una atestación válida.

Antes de habilitar una cuenta real, G2 solicita la evidencia por la vía autorizada. Se verifica el DPA vigente, la cuenta efectiva, que no se usa el contenido para entrenamiento y que la configuración aplica la retención más corta acreditada o nula cuando esté disponible. Se comprueba por separado que el trazado está apagado en la API y el worker del piloto; se reportan solo nombres de variables y estado, nunca valores de credenciales. Mientras falte evidencia de tratamiento o autorización, el envío documental real sigue cerrado.

## Relación con otras decisiones

- [ADR-027](./ADR-027-processing-authority-checkpoint-lineage.md) gobierna la autoridad técnica de ejecución y la identidad de revisión; no concede permiso de divulgación.
- [ADR-037, D5](./ADR-037-phase-2-project-controls.md) y la decisión de [#1470](https://github.com/AI-Gen-AI/C2Pro/pull/1470) mantienen una autorización separada: la activa y revoca un administrador por proyecto y queda auditada. Su salida es cerrada: solo etiquetas de rol y referencias de cláusula y página, sin texto del contrato. D5 no concede permiso de salida de IA ni se habilita con la autorización de este ADR.

Se descarta usar la tasa de detección de N2 como permiso de envío, activar el procesamiento para todo el tenant por defecto o recurrir al texto original o a otro proveedor cuando la puerta rechaza un envío.

## Enmienda del 1/1/2027: proyectos sintéticos o de prueba

**Estado:** decisión de producto del fundador, 1/1/2027. Amplía el punto 4 de la decisión; no cambia
nada más del ADR.

Un proyecto **marcado explícitamente como sintético o de prueba** no exige autorización de cliente
para enviar sus documentos al proveedor de IA. El motivo es el del punto 4: si el proyecto no
contiene datos de ningún cliente, no hay cliente cuyo consentimiento recabar. La marca es una
declaración por proyecto, no por documento ni por revisión.

Qué exime y qué no:

- **Exime** de la exigencia de `project_ai_customer_authorizations` y del evento de concesión: sin
  autorización registrada, el proyecto marcado puede analizar. Solo mientras el proyecto no tenga
  **historial de autorización de cliente**: una autorización registrada por operación, una concesión
  o una revocación son historial del cliente, y desde ese momento la marca deja de eximir. Una
  revocación posterior a la marca prevalece sobre ella, y declarar un proyecto con historial se
  rechaza en la base de datos (el trigger devuelve `PROJECT_SYNTHETIC_CUSTOMER_HISTORY`).
- **Exige datos sintéticos**: un proyecto marcado debe contener solo datos de prueba. Nunca se
  suben documentos reales de un cliente a un proyecto sintético: la marca supone que no hay cliente
  cuyos datos salgan, y subirlos la convertiría en una exención sin consentimiento.
- **No exime** de la atestación del destino (no entrenamiento, retención mínima verificada o nula),
  de la identidad de la credencial y del modelo, ni de las comprobaciones de endpoint y `store`. La
  marca exime el permiso del cliente, no los controles técnicos del proveedor. Tampoco cambia la
  pantalla de consentimiento ni la administración de IA del proyecto: siguen existiendo, y siguen
  siendo el camino cuando el proyecto deja de ser sintético.

Cómo se otorga:

- Solo puede declararla o retirarla un **administrador activo del tenant** (`admin`; el enum real
  de `public.users.role` es `admin|user|viewer|api`, no existe `owner`), por
  la vía de operación: `apps/api/scripts/project_synthetic_mark.py` con `--declare` o `--withdraw`,
  `--operator`, `--reason` y `--confirm`. Un miembro del proyecto no puede eximir su propio proyecto:
  el trigger de la base de datos rechaza cualquier otro actor.
- La marca vive en `project_synthetic_data_declarations`, append-only: la última declaración manda y
  cada fila guarda actor, operador, motivo, instante y secuencia. Actualizar o borrar una fila está
  prohibido por trigger. La declaración toma el mismo bloqueo de proyecto que la puerta de salida,
  así que no puede colarse en mitad de un envío.
- La pantalla de autorización de IA y la cabecera del proyecto muestran que el proyecto es
  sintético. Quién puso la marca se muestra solo a los administradores de IA del proyecto, con el
  mismo criterio que las referencias de evidencia.
- La base de la salida queda registrada como `project_synthetic`, nunca como consentimiento de
  cliente, para que el registro de auditoría no confunda una exención con un permiso.

Queda abierto, para cuando el producto lo necesite: si la marca debe eximir también la atestación
del destino en un entorno de pruebas sin cuenta verificada. Hoy no lo hace (punto 3 y 4 de este
ADR).
