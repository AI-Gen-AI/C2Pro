# ADR-037: Fase 2, WBS genérica, plan de compras y registro de roles y entidades con RACI

**Estado:** Decisión inicial aprobada por Jesús el 23/12/2026 en `6acda044`, con autorización para empezar por la WBS mínima. Esta revisión incorpora las aclaraciones solicitadas ese mismo día; queda pendiente su revisión técnica, sin ampliar la autorización a las demás entregas.

**Fecha:** 2026-12-23

**Alcance:** Fase 2 de Journey v1 en `integration/journey-v1`.

## Contexto y límites

La Fase 1 gobierna las revisiones de contrato, cronograma y presupuesto y muestra plazos, alertas y Salud. La Fase 2 usa esas fuentes para proponer la estructura del trabajo, planificar las compras y relacionar roles, entidades y responsabilidades. La estructura sirve para proyectos EPC y también para desarrollo de software; no impone una taxonomía sectorial. No se vuelve a aprobar documentos ni se crea otro presupuesto, cronograma o árbol canónico.

El [inventario B1](https://github.com/AI-Gen-AI/C2Pro/pull/1453) separa las capacidades existentes de lo que falta construir. [N5](../../../apps/api/src/analysis/adapters/graph/nodes.py) aporta extracción al grafo, no una WBS aprobada. [N6 y N7](../../../apps/api/src/analysis/adapters/graph/nodes_extended.py) producen salidas del grafo, no sustituyen el [flujo persistente de RACI](../../../apps/api/src/stakeholders/adapters/http/raci_router.py) ni garantizan por sí solos anonimización o un único A. No se reutiliza el retorno de N6 a texto sin anonimizar. El [adaptador actual de compras](../../../apps/api/src/procurement/adapters/persistence/snapshot_repository.py) devuelve un ejemplo; no hay un plan persistente que lea fuentes aprobadas. Presupuesto y BOM pueden aportar piezas reutilizables, pero no definen la granularidad de los paquetes.

## Fuentes y autoridad

| Fuente o dato | Autoridad y uso |
| --- | --- |
| Contrato y modificaciones aprobadas, cuando existan | Alcance, obligaciones, roles y entidades designados. Cada referencia conserva cláusula, página o sección. Una sugerencia no crea una obligación contractual. |
| Cronograma aprobado | Actividades, fechas y plazos de referencia. Cuando se pueda identificar la actividad que necesita el suministro o trabajo, su inicio en la revisión aprobada fija la fecha en obra. Un plazo editado en el plan nunca modifica el cronograma. |
| Presupuesto aprobado, cuando exista | Partidas e importes de referencia y evidencia de alcance. Dividir una partida para comprarla no cambia el presupuesto ni obliga a copiar su desglose. |
| WBS aportada por el usuario, propuesta determinista o de IA, o combinación | Origen de una propuesta, no una segunda WBS canónica. Solo la versión exacta aprobada por el usuario es canónica. |
| Plazo del plan, estado y evidencia del proveedor | Datos operativos del plan con su procedencia. Se distinguen de la planificación aprobada y no reescriben contrato, cronograma ni presupuesto. |

Se conserva la revisión y el localizador de cada evidencia. Una revisión propuesta no reemplaza la fuente aprobada ni sus referencias operativas. Al aprobarse una nueva revisión se reevalúan los enlaces y avisos afectados conservando historial. Un enlace ambiguo, obsoleto o ausente se indica; no se sustituye en silencio ni se supone «en plazo».

## D1 · WBS genérica: cargar, proponer o combinar

Una sola WBS canónica por proyecto, con raíz implícita, identidad estable y cambios gobernados según [ADR-025](ADR-025-canonical-project-controls-wbs-backbone.md), [ADR-029](ADR-029-wbs-governance-identity-baseline.md) y [ADR-030](ADR-030-wbs-intelligence-proposals-qualification-profiles.md). El modelo de nodos no depende de un sector. Puede describir, por ejemplo, un montaje EPC o un paquete de desarrollo de software sin cambiar las reglas de identidad ni aprobación.

1. **Cargar:** el usuario carga su WBS; la IA la revisa y propone mejoras.
2. **Proponer:** el usuario elige en la misma interfaz de proveedor de propuestas entre dos vías. La determinista es la primera para la demo: usa el tipo de proyecto (EPC, software u otros perfiles) y el cronograma y presupuesto aprobados, con el origen de cada nodo. La vía con modelo usa el tipo y las fuentes aprobadas disponibles para proponer una WBS inicial; se desarrolla en paralelo y puede mostrarse como preliminar si no está completa. Cualquier dato del proyecto que llegue al modelo pasa primero por la anonimización N2, sin retorno a texto sin anonimizar, y se registra el coste de cada ejecución con cargo al proyecto. Cada nodo de IA se marca «propuesto por C2Pro», lleva justificación y se puede aceptar, editar o descartar.
3. **Combinar:** se usa la WBS importada y se comparan o incorporan mejoras sustentadas por las fuentes aprobadas, sin crear otro árbol canónico.

La propuesta explica el origen de cada nodo: fila o sección importada, evidencias de las fuentes aprobadas o edición manual, según corresponda. Aceptar o editar una sugerencia no aprueba nada: solo una acción humana explícita puede incorporarla a un borrador. Ni la importación, ni el proveedor determinista, ni la IA presentan o aprueban cambios, ni escriben en la WBS canónica.

Según ADR-029/030, **solo un humano con permiso de aprobación** (`admin` en una sesión del tenant) puede aprobar. Se aplica la separación de funciones de ADR-029: aprobador distinto de quien presentó el candidato por defecto, con la excepción explícita para tenant de administrador único y registro de esa excepción. La aprobación queda ligada al digest exacto del conjunto de cambios presentado. Bajo el bloqueo del proyecto se verifica el digest y que la base sigue vigente; la aprobación y la aplicación del árbol válido, con su línea base, disposición de enlaces y eventos, se confirman en una sola transacción o no se aplica nada.

La descomposición tiene **cuatro niveles por defecto, configurable por proyecto hasta cinco**. La raíz implícita del proyecto no es un nivel de descomposición guardado. Este es el límite del flujo de Fase 2 por proyecto, no una taxonomía universal ni una creación de otra raíz. Un **nodo final es una pieza ejecutable y contratable**. Si una importación o una propuesta supera el límite del proyecto, el usuario debe resolverlo antes de aprobar: no se trunca en silencio. Actividades y partidas se vinculan con evidencia, no se convierten en nodos de forma automática. Las mejoras avanzadas de WBS podrán explicar la cobertura: partida sin actividad, actividad sin partida y alcance contractual sin nodo. Si la fuente falta, se muestra «no evaluado». No se exponen identificadores internos.

## D2 · Paquetes de compra: archivo o propuesta de IA

Los paquetes se cargan desde un archivo del usuario o los propone la IA para que el usuario los revise. **Cada paquete operativo se enlaza a un nodo vigente de la WBS aprobada del mismo proyecto y tenant. El servidor rechaza cualquier alta o actualización sin ese enlace; tampoco valen nodos de borrador, retirados ni de otro proyecto o tenant.** Las filas de importación o propuestas sin resolver se pueden señalar para revisión, pero no se guardan como paquetes operativos sin nodo.

Si un cambio de WBS retira el nodo, los paquetes operativos afectados requieren una reasignación explícita a un nodo válido del árbol resultante antes de aplicar el cambio. Si falta alguna, se bloquea su aplicación: ni reasignación automática ni paquete operativo huérfano. Se conserva en el historial el vínculo anterior con su nodo y línea base; un vínculo histórico no vale como enlace operativo.

El plan no depende de la granularidad presupuestaria. Una partida se puede dividir en componentes, como suministro e instalación, y cada componente conserva su estrategia: **suministro propio**, **subcontrata con suministro** o **subcontrata solo montaje**. Si hay un reparto de cantidades o importes, se documenta sin duplicar la partida ni modificar el original. Una propuesta no envía ofertas, no adjudica y no emite pedidos. El plan y el Excel mantienen las mismas referencias legibles, componentes, estados, plazos y alertas.

### Estados e historial del paquete

Estados del plan: **pendiente de pedir ofertas → en ofertas → adjudicado → pedido emitido → en fabricación → en tránsito → recibido en obra**. El usuario cambia el estado y queda registrada la fecha de cada cambio en el historial; se conserva el recorrido, no solo el estado actual. Una actualización de fecha por parte de un proveedor no da por aprobado un cambio de estado. Este historial alimenta el indicador y la alerta de plazo de ofertas vencido sin adjudicar. El aviso no desaparece por estar «en ofertas». Un estado que acredita que el paquete ya fue adjudicado no se trata como pendiente de adjudicación; no se inventa su fecha histórica si falta.

## D3 · Dos plazos editables en el plan, sin modificar el cronograma

El plan muestra **una columna de plazos por nodo de la WBS**, en el nivel de detalle que elija el usuario. Distingue **plazo de entrega** y **plazo de ejecución de la actividad**. Al cambiar el nivel de detalle no se inventa un plazo para un nodo que no tenga dato explícito o una derivación respaldada. Cuando corresponda, la vista muestra también la fecha en obra y la actividad del cronograma aprobado desde la que se obtiene.

La IA revisa ambos plazos, avisa si no cuadran con el contrato o el cronograma, y propone un plazo con fuente cuando falta. El usuario siempre puede editar ambos plazos. **La edición se guarda como plazo del plan y nunca modifica el cronograma aprobado.** Si un plazo del plan no coincide con su referencia aprobada, se muestra un aviso de diferencia con ambos valores y sus fuentes; si no hay referencia comparable, se indica por qué. No hay tabla de plazos por categoría.

## D4 · Estimar con fuente, confirmar y actualizar

No hay plazos fijos. Por paquete se guardan fabricación, Incoterm, transporte, inspección o FAT (prueba de aceptación en fábrica) y aduanas cuando apliquen, además de los tiempos de petición de ofertas y adjudicación. El Incoterm describe responsabilidades; no es una duración. Se distinguen los pasos que no aplican de los que carecen de dato. Se conserva la lógica de calcular hacia atrás desde la fecha en obra: el recorrido aplicable permite obtener el límite de adjudicación y, al considerar petición de ofertas y adjudicación, el límite para iniciar la petición. Se respetan el orden y los solapes respaldados, sin sumar dos veces una espera. No se presenta un límite como confirmado cuando faltan datos.

La misma regla se aplica al plazo de **entrega** y al plazo de **ejecución de la actividad**: la IA estima, etiqueta el resultado e indica de dónde lo obtuvo; el usuario lo confirma o lo edita. Nunca se confirma solo. Se preserva la procedencia y se distingue una estimación de IA, una confirmación del usuario y una fecha confirmada por el proveedor. Al incorporar esta última se actualiza el plan, se mantiene el historial y se recalculan las alertas con el motor de Fase 1. No se altera el cronograma aprobado ni se considera recibido el suministro por tener fecha confirmada.

## D5 · Roles contractuales y roles sugeridos

El registro extrae **roles y entidades designados en el contrato aprobado, no personas**, y enlaza la evidencia. La extracción pasa por N2; si no puede verificarse la fuente aprobada y segura, se detiene, sin volver al texto sin anonimizar. No se guardan datos personales extraídos ni se exponen en citas, trazas o exportaciones de extracción. La asignación de una persona a un rol es opcional y la realiza el usuario autorizado; los contactos son manuales, con acceso por proyecto y fuera de la entrada de IA.

La IA también propone roles ausentes que conviene cubrir según el tipo de proyecto, y explica por qué. Por ejemplo, coordinación de seguridad y salud o control de calidad cuando el proyecto lo requiera; no son una plantilla impuesta a todos los sectores. La propuesta **solo entra en el registro si el usuario la acepta** y se marca **«propuesto por C2Pro»** para distinguirla de una designación contractual. Si el usuario no la acepta, no aparece como rol registrado ni como obligación del contrato.

## D6 · RACI, sin cambios

Una fila por **paquete de la WBS** o por **obligación contractual clave**, con **R** (ejecuta), **A** (responde), **C** (se consulta), **I** (se informa) y **exactamente un A** por fila válida. Si una propuesta aún no cumple, puede mostrarse como borrador, pero el servidor rechaza guardar una fila operativa sin A o con más de un A. Ni la IA ni una revisión nueva de la fuente reasignan responsabilidades automáticamente.

## D7 · Compras en plazo, alertas y Salud

Se reutilizan la evaluación por fecha de corte, el escalado y el ciclo de vida de [Fase 1](../../runbooks/journey-v1-pilot-deadline-escalation.md), con procedencia propia de compras. Se mantienen las señales de **plazo de ofertas vencido sin adjudicar** y **llegada a obra inviable**. Para la primera se cruza el límite vencido con el estado registrado a la fecha de corte; para la segunda se compara la previsión o fecha confirmada con la necesidad en obra. Las fechas y el historial de estados permiten distinguir el riesgo actual de una estimación o de datos incompletos. Una actualización del plan, una fecha confirmada por el proveedor, un cambio de estado o una revisión aprobada que afecta al enlace vuelve a evaluar las alertas sin duplicarlas.

**Compras en plazo** muestra qué porcentaje de paquetes va bien para su fecha en obra y cuáles ponen en riesgo un hito, con su motivo, actividad o hito enlazado. Se muestra **en el Plan de compras y en Alertas durante el piloto**. Se propone presentar el recuento y el denominador junto con los paquetes que no se pueden evaluar: sin evidencia no se marca un paquete como en plazo ni como atraso confirmado. Se distingue una estimación de una fecha confirmada.

**Punto abierto pospiloto:** con datos reales del piloto se valorará si Compras en plazo debe afectar a Salud, mediante el mismo proceso de revisión y calibración de [ADR-036](ADR-036-full-health-b10.md). Hasta que exista esa decisión, **no cambia la fórmula, las dimensiones, los topes ni la compuesta de Salud**. El piloto no añade el indicador a Entregables ni cambia puntuaciones.

## Decisiones para Jesús: versión final para revisión

| Decisión | Qué queda en el ADR |
| --- | --- |
| **D1 · WBS genérica** | EPC y software. Cargar y revisar la WBS, proponer desde fuentes aprobadas o combinar ambas vías. El usuario edita y aprueba. Cuatro niveles por defecto, hasta cinco configurables; nodo final ejecutable y contratable. |
| **D2 · Paquetes** | Carga desde archivo o propuesta de IA. El servidor exige enlace a un nodo WBS. Se mantienen componentes y sus tres estrategias de contratación. |
| **D3 · Plazos por nodo** | Entrega y ejecución en el nivel WBS elegido. La IA contrasta y propone cuando falta un plazo; el usuario edita. El plazo se guarda en el plan, avisa de diferencias y nunca cambia el cronograma aprobado. |
| **D4 · Confirmaciones** | Se mantienen condiciones y plazos por paquete y se amplía la regla a ejecución: la IA estima con fuente, el usuario confirma. Una fecha confirmada por el proveedor actualiza el plan y recalcula alertas. |
| **D5 · Roles que faltan** | La IA explica por qué propone un rol ausente. Solo se añade si el usuario lo acepta y queda marcado «propuesto por C2Pro». Los roles designados por contrato conservan su evidencia. |
| **D6 · RACI** | Sin cambios: una fila por paquete de la WBS o por obligación contractual clave, con R, A, C e I y un único A por fila válida. |
| **D7 · Compras en plazo** | Plan y Alertas durante el piloto. Estudiar con datos reales si afecta a Salud, siguiendo ADR-036; no cambia la fórmula ahora. |

**Además:** siete estados de paquete con fecha e historial. Orden de construcción: **WBS mínima → Compras → Roles y RACI → WBS avanzada**. La revisión actual documenta las aclaraciones posteriores a la aprobación inicial.

## Orden de construcción y pruebas de aceptación

Antes de construir se conserva el cierre de Fase 1: A1 y A2 con B1 y B2 en paralelo; A2 espera la fusión de #1450 y comprueba A aprobada → C propuesta → C aprobada, incluido el recálculo de Plazos y Salud y la exclusión motivada del hito de la cláusula 3.2. A3, A4, A5, A6 y los esquemas B3 siguen su encargo propio. B3 lleva datos simulados y no es código de producto.

Tras la aprobación de `6acda044`, el orden de Fase 2 es el siguiente, con el objetivo de tener algo enseñable a mediados de enero, no como fecha de entrega comprometida:

| Paso | Entrega y prueba mínima |
| --- | --- |
| **1 · WBS mínima** | Cargar o proponer, combinar, editar y aprobar. Gate 0 sintético para EPC y software; cuatro niveles por defecto y hasta cinco por proyecto, validación de profundidad, evidencia de nodos y aprobación del árbol exacto. Ninguna propuesta escribe en la WBS canónica. |
| **2 · Plan de compras** | Cargar o proponer paquetes, rechazar sin nodo válido; comprobar componentes, estrategias, los dos plazos en el nivel elegido, Incoterm, confirmaciones e historial de los siete estados. Verificar aviso de diferencia sin mutar el cronograma, oferta vencida sin adjudicación, recálculo tras una fecha del proveedor, riesgo de hito e indicador en Plan y Alertas sin alterar Salud. Incluir Excel y una demostración sintética del recorrido que ya esté disponible. |
| **3 · Roles y RACI** | Distinguir entidad o rol contractual de rol sugerido y aceptado; sin aceptación no entra al registro. Probar cita segura, persona manual opcional, rechazo de cero o dos A, y RLS en PostgreSQL. |
| **4 · Mejoras avanzadas de WBS** | Añadir revisión y navegación de cobertura, enlaces con evidencia y los tres huecos: partida sin actividad, actividad sin partida y alcance contractual sin nodo. Comprobar tratamiento explícito de fuentes ausentes y revisiones propuestas. |

La prueba final del piloto va en `docs/runbooks/` para G2 y no reordena los cuatro pasos. Solo se usan datos sintéticos en construcción, CI y demostración; nunca se suben documentos reales. Cualquier tabla nueva exige RLS y pruebas en PostgreSQL; la numeración de migraciones se comprueba en Alembic y su espejo en Supabase. Una rama y una PR por tarea contra `integration/journey-v1`, sin forzar push. Actions, Codecov ≥ 80 % cuando hay líneas medibles y SonarCloud, sin bajar umbrales. Cada entrega incluye `c2pro-implementation-result-v1` y capturas si cambia la interfaz. G5 revisa; G2 fusiona.

**Alcance:** Jesús aprobó el inicio de la WBS mínima. Un CI verde o una revisión técnica no equivalen a aprobación de otras entregas. Esta PR solo cambia documentación: no cambia producto, interfaz, API, tablas, migraciones ni CI.
