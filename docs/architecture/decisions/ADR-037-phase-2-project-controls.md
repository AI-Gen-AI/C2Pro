# ADR-037: Fase 2, WBS genérica, plan de compras y registro de roles y entidades con RACI

**Estado:** Decisión inicial aprobada por Jesús el 23/12/2026 en `6acda044`, con autorización para empezar por la WBS mínima. Esta revisión incorpora las aclaraciones solicitadas ese mismo día; queda pendiente su revisión técnica, sin ampliar la autorización a las demás entregas. La enmienda del 26/12/2026 define el plan de compras como lista de paquetes y la WBS como forma de agrupar, filtrar y consultar cobertura.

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

## Perfil de proyecto (futuro)

El motor de ingesta, cruce y evidencia es agnóstico al dominio. La taxonomía de obligaciones, los tipos de paquete, las plantillas de hitos de compra y el vocabulario son configuración por proyecto, no reglas fijas en el código. Hoy el único perfil de dominio es EPC/construcción. No se construirá un marco de perfiles hasta que el piloto EPC demuestre que los clientes se quedan. Compras aplica ya este principio: tipos, plantillas y plazos por defecto se definen como datos configurables por proyecto.

## D1 · WBS genérica: cargar, proponer o combinar

Una sola WBS canónica por proyecto, con raíz implícita, identidad estable y cambios gobernados según [ADR-025](ADR-025-canonical-project-controls-wbs-backbone.md), [ADR-029](ADR-029-wbs-governance-identity-baseline.md) y [ADR-030](ADR-030-wbs-intelligence-proposals-qualification-profiles.md). El modelo de nodos no depende de un sector. Puede describir, por ejemplo, un montaje EPC o un paquete de desarrollo de software sin cambiar las reglas de identidad ni aprobación.

1. **Cargar:** el usuario carga su WBS; la IA la revisa y propone mejoras.
2. **Proponer:** el usuario elige en la misma interfaz de proveedor de propuestas entre dos vías. La determinista es la primera para la demo: usa el tipo de proyecto (EPC, software u otros perfiles) y el cronograma y presupuesto aprobados, con el origen de cada nodo. La vía con modelo usa el tipo y las fuentes aprobadas disponibles para proponer una WBS inicial; se desarrolla en paralelo y puede mostrarse como preliminar si no está completa. Cualquier dato del proyecto que llegue al modelo pasa primero por la anonimización N2, sin retorno a texto sin anonimizar, y se registra el coste de cada ejecución con cargo al proyecto. Cada nodo de IA se marca «propuesto por C2Pro», lleva justificación y se puede aceptar, editar o descartar.
3. **Combinar:** se usa la WBS importada y se comparan o incorporan mejoras sustentadas por las fuentes aprobadas, sin crear otro árbol canónico.

La propuesta explica el origen de cada nodo: fila o sección importada, evidencias de las fuentes aprobadas o edición manual, según corresponda. Aceptar o editar una sugerencia no aprueba nada: solo una acción humana explícita puede incorporarla a un borrador. Ni la importación, ni el proveedor determinista, ni la IA presentan o aprueban cambios, ni escriben en la WBS canónica.

Según ADR-029/030, **solo un humano con permiso de aprobación** (`admin` en una sesión del tenant) puede aprobar. Se aplica la separación de funciones de ADR-029: aprobador distinto de quien presentó el candidato por defecto, con la excepción explícita para tenant de administrador único y registro de esa excepción. La aprobación queda ligada al digest exacto del conjunto de cambios presentado. Bajo el bloqueo del proyecto se verifica el digest y que la base sigue vigente; la aprobación y la aplicación del árbol válido, con su línea base, disposición de enlaces y eventos, se confirman en una sola transacción o no se aplica nada.

La descomposición tiene **cuatro niveles por defecto, configurable por proyecto hasta cinco**. La raíz implícita del proyecto no es un nivel de descomposición guardado. Este es el límite del flujo de Fase 2 por proyecto, no una taxonomía universal ni una creación de otra raíz. Un **nodo final es una pieza ejecutable y contratable**. Si una importación o una propuesta supera el límite del proyecto, el usuario debe resolverlo antes de aprobar: no se trunca en silencio. Actividades y partidas se vinculan con evidencia, no se convierten en nodos de forma automática. Las mejoras avanzadas de WBS podrán explicar la cobertura: partida sin actividad, actividad sin partida y alcance contractual sin nodo. Si la fuente falta, se muestra «no evaluado». No se exponen identificadores internos.

## D2 · Paquetes de compra: archivo o propuesta de IA

El plan de compras es una **lista propia de paquetes**, no una copia de la WBS. Los paquetes se cargan desde un archivo del usuario o los propone la IA para revisión. **Cada paquete operativo se enlaza a uno o varios nodos vigentes de la WBS aprobada del mismo proyecto y tenant.** El servidor exige al menos un enlace válido y rechaza enlaces a nodos en borrador, retirados o de otro proyecto o tenant. Las propuestas sin resolver no se guardan como paquetes operativos. La vista principal es la lista de paquetes; la WBS sirve para agruparla y filtrarla. Si el proyecto tiene fases, los enlaces del paquete quedan en la rama de su fase.

**Entrega por cortes:** hoy el esquema solo guarda un nodo WBS por paquete. El primer corte usa ese enlace real y no simula enlaces múltiples. El guardado de varios enlaces llegará después de que se fusione #1480 y se verifique la topología final de migraciones de Alembic y su espejo en Supabase.

Si un cambio de WBS retira nodos, cada vínculo operativo afectado requiere una resolución explícita antes de aplicar el cambio, sin dejar ningún paquete sin un enlace vigente. No se reasignan enlaces automáticamente. El historial conserva cada vínculo anterior con su nodo y línea base; no cuenta como enlace operativo.

El plan no depende de la granularidad presupuestaria. Una partida se puede dividir en componentes, como suministro e instalación, y cada componente conserva su estrategia: **suministro propio**, **subcontrata con suministro** o **subcontrata solo montaje**. Si hay un reparto de cantidades o importes, se documenta sin duplicar la partida ni modificar el original. Una propuesta no envía ofertas, no adjudica y no emite pedidos. El plan y el Excel mantienen las mismas referencias legibles, componentes, estados, plazos y alertas.

Los tipos de paquete son **Suministro**, **Subcontrato** y **Mixto**. El tipo determina qué plazos se restan, no cómo se mide la cobertura. En la ficha se guardan proveedor, número de pedido o contrato, fabricación, transporte, movilización, ciclo de compra o contratación, Incoterm 2020 y partida presupuestaria enlazada, según corresponda. El ciclo tiene un valor por defecto configurable por proyecto.

### Estados e historial del paquete

Estados del plan: **pendiente de pedir ofertas → en ofertas → adjudicado → pedido emitido → en fabricación → en tránsito → recibido en obra**. El usuario cambia el estado y queda registrada la fecha de cada cambio en el historial; se conserva el recorrido, no solo el estado actual. Una actualización de fecha por parte de un proveedor no da por aprobado un cambio de estado. El historial aporta evidencia para clasificar la cobertura y evaluar alertas a una fecha de corte. No se inventan fechas históricas ni documentos de compra.

## D3 · Dos plazos editables en el plan, sin modificar el cronograma

El plan muestra los plazos **por paquete**. Distingue **plazo de entrega** y **plazo de ejecución de la actividad**. Al agrupar por la WBS se muestra el próximo límite respaldado de los paquetes que faltan, no se inventa un plazo para el nodo. Cuando corresponda, la vista muestra también la fecha en obra y la actividad del cronograma aprobado desde la que se obtiene.

La IA revisa ambos plazos, avisa si no cuadran con el contrato o el cronograma, y propone un plazo con fuente cuando falta. El usuario siempre puede editar ambos plazos. **La edición se guarda como plazo del plan y nunca modifica el cronograma aprobado.** Si un plazo del plan no coincide con su referencia aprobada, se muestra un aviso de diferencia con ambos valores y sus fuentes; si no hay referencia comparable, se indica por qué. No hay tabla de plazos por categoría.

## D4 · Estimar con fuente, confirmar y actualizar

No hay plazos universales: se pueden configurar valores por defecto por proyecto. El detalle operativo conserva inspección o FAT (prueba de aceptación en fábrica), aduanas y los hitos de petición de ofertas y adjudicación cuando apliquen. El Incoterm describe responsabilidades; no es una duración. Se distingue lo que no aplica de lo que carece de dato. Se respetan el orden y los solapes respaldados, sin sumar dos veces una espera.

### Comprar antes de

La fecha límite para lanzar la compra o contratación se calcula hacia atrás desde la actividad enlazada del **cronograma aprobado**:

| Tipo | Fecha «comprar antes de» |
| --- | --- |
| Suministro | Fecha necesaria en obra − (fabricación + transporte) − ciclo de compra. |
| Subcontrato | Inicio de ejecución − movilización − ciclo de contratación. |
| Mixto | Con componentes en paralelo y fechas verificadas, se toma el menor de los límites aplicables, sin sumar los ciclos. Si hay dependencia explícita, se usa la secuencia acreditada sin contar un tramo dos veces. Si faltan datos necesarios, no se calcula. |

El paquete muestra la fecha límite, los días restantes y su procedencia. Para Suministro el plazo del paquete es fabricación + transporte + ciclo de compra; para Subcontrato, movilización + ciclo de contratación. Las bandas de Compras son proporcionales a ese plazo:

| Estado | Regla para un paquete que aún no está comprado |
| --- | --- |
| **Tarde** | La fecha límite ya pasó. Se evalúa primero. |
| **Justo** | La fecha límite no ha pasado y los días restantes son estrictamente inferiores al mayor valor entre el mínimo de días y el porcentaje del plazo. Por defecto: 25 %, o 50 % si el paquete es crítico; mínimo 3 días en ambos casos. |
| **A tiempo** | La fecha límite no ha pasado y los días restantes igualan o superan ese umbral. |

Los porcentajes, el mínimo y el criterio de criticidad (camino crítico o marcado manual) son configurables por proyecto. Un paquete comprado queda fuera de esta clasificación de lanzamiento. Si falta la fecha aprobada o un plazo aplicable, no se afirma un estado de plazo. Los datos confirmados se guardan en el plan y se muestran tras volver a abrirlo; una consulta sin guardar no sustituye al dato persistido.

La misma regla se aplica al plazo de **entrega** y al plazo de **ejecución de la actividad**: la IA estima, etiqueta el resultado e indica de dónde lo obtuvo; el usuario lo confirma o lo edita. Nunca se confirma solo. Se preserva la procedencia y se distingue una estimación de IA, una confirmación del usuario y una fecha confirmada por el proveedor. Al incorporar esta última se actualiza el plan, se mantiene el historial y se recalculan las alertas con el motor de Fase 1. No se altera el cronograma aprobado ni se considera recibido el suministro por tener fecha confirmada.

## D5 · Roles contractuales y roles sugeridos

El registro extrae **roles y entidades designados en el contrato aprobado, no personas**, y enlaza la evidencia. La extracción pasa por N2; si no puede verificarse la fuente aprobada y segura, se detiene, sin volver al texto sin anonimizar. No se guardan datos personales extraídos ni se exponen en citas, trazas o exportaciones de extracción. La asignación de una persona a un rol es opcional y la realiza el usuario autorizado; los contactos son manuales, con acceso por proyecto y fuera de la entrada de IA.

La IA también propone roles ausentes que conviene cubrir según el tipo de proyecto, y explica por qué. Por ejemplo, coordinación de seguridad y salud o control de calidad cuando el proyecto lo requiera; no son una plantilla impuesta a todos los sectores. La propuesta **solo entra en el registro si el usuario la acepta** y se marca **«propuesto por C2Pro»** para distinguirla de una designación contractual. Si el usuario no la acepta, no aparece como rol registrado ni como obligación del contrato.

## D6 · RACI, sin cambios

Una fila por **paquete de la WBS** o por **obligación contractual clave**, con **R** (ejecuta), **A** (responde), **C** (se consulta), **I** (se informa) y **exactamente un A** por fila válida. Si una propuesta aún no cumple, puede mostrarse como borrador, pero el servidor rechaza guardar una fila operativa sin A o con más de un A. Ni la IA ni una revisión nueva de la fuente reasignan responsabilidades automáticamente.

## D7 · Cobertura por WBS, calendario y alertas

**Qué hay comprado y qué falta.** La vista principal lista cada paquete una sola vez. Al agrupar o filtrar por la WBS aprobada, cada nodo muestra un único estado, sin columnas de recuento. Al abrir un nodo se muestran los paquetes que faltan y, si se puede calcular, su próximo límite. Un paquete enlazado a varios nodos no se duplica dentro del resultado de una misma rama.

| Estado de cobertura | Correspondencia |
| --- | --- |
| **Cubierto** | Todos los paquetes del nodo y sus descendientes tienen pedido o contrato emitido acreditado. |
| **Parcial** | Hay paquetes comprados y queda alguno por comprar o por verificar. Muestra qué falta y el próximo límite verificable. |
| **En curso** | No hay ningún paquete con pedido o contrato emitido acreditado y al menos uno está **en ofertas** o **adjudicado** sin emisión acreditada. Si los demás no se han iniciado, el nodo sigue **En curso**. |
| **Pendiente** | Hay paquetes vinculados y todos están **pendientes de pedir ofertas**; no se ha iniciado ninguno. |
| **Sin compras** | No hay paquetes vinculados al nodo ni a sus descendientes. |

Las ofertas y la adjudicación no cuentan como compra. **Pedido emitido**, **en fabricación**, **en tránsito** y **recibido en obra** cuentan como comprados solo si la emisión del pedido o contrato está acreditada. Si falta esa evidencia y tampoco consta si se abrió el proceso, el detalle señala la falta de verificación: no se infiere que el paquete esté comprado ni que no se haya iniciado. Si ya hay otra compra acreditada, el nodo es **Parcial**. Estos estados del nodo no cambian los siete estados del paquete ni el semáforo de plazo.

**Cuándo hay que comprar.** El detalle del paquete muestra «comprar antes de» (D4) y la actividad aprobada que lo respalda. El calendario lista lo que hay que lanzar en los próximos **30, 60 y 90 días**, ordenado por fecha límite y usando los mismos datos guardados que la vista de cobertura. El Excel lee la misma proyección.

**Alertas de C4.** Las alertas de Compras usan las mismas bandas proporcionales y la misma configuración que la lista. Se conserva la fecha en obra y su evidencia para la comprobación de llegada. Un cambio confirmado o una revisión aprobada que afecte a un enlace vuelve a evaluar las alertas sin duplicarlas. Las pruebas de C4 se ajustan a estas reglas. Los [plazos contractuales de Fase 1](../../runbooks/journey-v1-pilot-deadline-escalation.md) y sus bandas no cambian.

**Punto abierto pospiloto:** con datos reales del piloto se valorará si el seguimiento de Compras debe afectar a Salud, mediante el mismo proceso de revisión y calibración de [ADR-036](ADR-036-full-health-b10.md). Hasta que exista esa decisión, **no cambia la fórmula, las dimensiones, los topes ni la compuesta de Salud**. El piloto no añade el indicador a Entregables ni cambia puntuaciones.

## D8 · Tres importes por paquete y coste previsto aprobado (decisión del 27/12)

Cada paquete y cada nodo de la WBS aprobada muestran tres importes que **nunca se mezclan**:

| Importe | Origen |
| --- | --- |
| **Contratado** | Línea del presupuesto contratado del proyecto (`contracted`), la misma que ya se usa en el plan. |
| **Coste previsto aprobado** | Rol nuevo `cost_baseline` del presupuesto, elegido por **selección de documento** y registrando quién y cuándo. No se usa el rol `forecast`: ese mezcla el coste del parser con la previsión actualizada. |
| **Comprado** | Importe del pedido o contrato emitido del paquete. |

De los tres salen dos comparaciones: **desviación vs previsto** (comprado − coste previsto) y **margen vs contratado** (contratado − comprado). Lo que no se pueda calcular se muestra como «sin dato», nunca como cero. Nada se suma ni se compara entre monedas distintas.

**Partidas.** Cada línea de coste cuelga de una partida del contratado por un **padre explícito**, nunca por el prefijo del código: con prefijos, `3.2.10` caería bajo `3.2.1` y un código repetido entre documentos se llevaría el coste de otro. El coste puede ir más desglosado que el contrato (`3.2.1` y `3.2.2` suman en `3.2`), el coste previsto de una partida es la suma de sus hijas `cost_baseline`, y el paquete se enlaza a la partida contratada. Todo queda alineado con la WBS a través del nodo de esa partida. El coste que no cuelga de ninguna partida se muestra como **coste sin partida contratada**, dentro del previsto como desglose y sin margen.

**Aprobación del piloto.** Basta la selección del documento como «presupuesto de coste aprobado», con quién y cuándo. No hay flujo de aprobación aparte.

**Fuera de alcance.** Contradictorios y modificados.

## Decisiones para Jesús: versión final para revisión

| Decisión | Qué queda en el ADR |
| --- | --- |
| **D1 · WBS genérica** | EPC y software. Cargar y revisar la WBS, proponer desde fuentes aprobadas o combinar ambas vías. El usuario edita y aprueba. Cuatro niveles por defecto, hasta cinco configurables; nodo final ejecutable y contratable. |
| **D2 · Paquetes** | Lista propia de paquetes, con uno o varios enlaces a la WBS aprobada; la WBS agrupa y filtra. Se mantienen componentes y sus tres estrategias de contratación. |
| **D3 · Plazos por paquete** | Entrega y ejecución por paquete; próximo límite verificable al agrupar por la WBS. La IA contrasta y propone cuando falta un plazo; el usuario edita. El plazo se guarda en el plan, avisa de diferencias y nunca cambia el cronograma aprobado. |
| **D4 · Confirmaciones** | Se mantienen condiciones y plazos por paquete y se amplía la regla a ejecución: la IA estima con fuente, el usuario confirma. Una fecha confirmada por el proveedor actualiza el plan y recalcula alertas. |
| **D5 · Roles que faltan** | La IA explica por qué propone un rol ausente. Solo se añade si el usuario lo acepta y queda marcado «propuesto por C2Pro». Los roles designados por contrato conservan su evidencia. |
| **D6 · RACI** | Sin cambios: una fila por paquete de la WBS o por obligación contractual clave, con R, A, C e I y un único A por fila válida. |
| **D7 · Cobertura y calendario** | Un estado por nodo, incluido **En curso**, sin recuentos; lista de paquetes, fecha límite y calendario 30/60/90. Bandas proporcionales en Compras y C4, sin alterar Salud ni los plazos de Fase 1. |

**Además:** siete estados de paquete con fecha e historial. Orden de construcción: **WBS mínima → Compras → Roles y RACI → WBS avanzada**. La enmienda actualiza el enfoque de Compras sin reordenar las entregas.

## Orden de construcción y pruebas de aceptación

Antes de construir se conserva el cierre de Fase 1: A1 y A2 con B1 y B2 en paralelo; A2 espera la fusión de #1450 y comprueba A aprobada → C propuesta → C aprobada, incluido el recálculo de Plazos y Salud y la exclusión motivada del hito de la cláusula 3.2. A3, A4, A5, A6 y los esquemas B3 siguen su encargo propio. B3 lleva datos simulados y no es código de producto.

Tras la aprobación de `6acda044`, el orden de Fase 2 es el siguiente, con el objetivo de tener algo enseñable a mediados de enero, no como fecha de entrega comprometida:

| Paso | Entrega y prueba mínima |
| --- | --- |
| **1 · WBS mínima** | Cargar o proponer, combinar, editar y aprobar. Gate 0 sintético para EPC y software; cuatro niveles por defecto y hasta cinco por proyecto, validación de profundidad, evidencia de nodos y aprobación del árbol exacto. Ninguna propuesta escribe en la WBS canónica. |
| **2 · Plan de compras** | Comprobar la lista principal, enlaces múltiples a nodos aprobados, filtros por WBS y fase, los cinco estados sin recuentos, incluidos **En curso** para ofertas o adjudicación sin compra y **Pendiente** solo para lo no iniciado, «comprar antes de» y bandas proporcionales, calendario 30/60/90 e igualdad con Excel. La demo verifica la fecha guardada tras recargar. Las alertas no alteran Salud ni los plazos contractuales de Fase 1. |
| **3 · Roles y RACI** | Distinguir entidad o rol contractual de rol sugerido y aceptado; sin aceptación no entra al registro. Probar cita segura, persona manual opcional, rechazo de cero o dos A, y RLS en PostgreSQL. |
| **4 · Mejoras avanzadas de WBS** | Añadir revisión y navegación de cobertura, enlaces con evidencia y los tres huecos: partida sin actividad, actividad sin partida y alcance contractual sin nodo. Comprobar tratamiento explícito de fuentes ausentes y revisiones propuestas. |

La prueba final del piloto va en `docs/runbooks/` para G2 y no reordena los cuatro pasos. Solo se usan datos sintéticos en construcción, CI y demostración; nunca se suben documentos reales. Cualquier tabla nueva exige RLS y pruebas en PostgreSQL; la numeración de migraciones se comprueba en Alembic y su espejo en Supabase. Una rama y una PR por tarea contra `integration/journey-v1`, sin forzar push. Actions, Codecov ≥ 80 % cuando hay líneas medibles y SonarCloud, sin bajar umbrales. Cada entrega incluye `c2pro-implementation-result-v1` y capturas si cambia la interfaz. G5 revisa; G2 fusiona.

**Alcance:** Jesús aprobó el inicio de la WBS mínima. Un CI verde o una revisión técnica no equivalen a aprobación de otras entregas. Esta PR solo cambia documentación: no cambia producto, interfaz, API, tablas, migraciones ni CI.
