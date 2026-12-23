# ADR-037: Fase 2, WBS enlazada, plan de compras y registro de roles y entidades con RACI

**Estado:** Propuesto. Incorpora la respuesta de Jesús del 23/12/2026. Pendiente de su revisión y aprobación final. No autoriza código de producto de Fase 2.

**Fecha:** 2026-12-23

**Alcance:** Fase 2 de Journey v1 en `integration/journey-v1`.

## Contexto y límites

La Fase 1 gobierna las revisiones de contrato, cronograma y presupuesto y muestra plazos, alertas y Salud. La Fase 2 usa esas fuentes para proponer la estructura del trabajo, planificar las compras y relacionar los roles y entidades del contrato con los responsables. No vuelve a aprobar documentos, no crea otro presupuesto ni otro cronograma y no añade una segunda WBS.

El [inventario B1](https://github.com/AI-Gen-AI/C2Pro/pull/1453) separa las capacidades existentes de lo que falta por construir. [N5](../../../apps/api/src/analysis/adapters/graph/nodes.py) aporta extracción al grafo, no una WBS aprobada. [N6 y N7](../../../apps/api/src/analysis/adapters/graph/nodes_extended.py) generan salidas del grafo, no otorgan autoridad ni sustituyen el [flujo persistente de RACI](../../../apps/api/src/stakeholders/adapters/http/raci_router.py). N6 puede caer a texto sin anonimizar si no recibe texto seguro; no se reutiliza ese comportamiento. N7 no garantiza un único A. El [adaptador de planificación de compras](../../../apps/api/src/procurement/adapters/persistence/snapshot_repository.py) devuelve un ejemplo, no un plan persistente que lea fuentes aprobadas. Los servicios de presupuesto y BOM pueden aportar piezas reutilizables; no definen la estructura ni la granularidad de los paquetes de compra.

## Fuentes y autoridad

| Fuente aprobada | Dato que aporta | Lo que no autoriza |
| --- | --- | --- |
| Contrato y modificaciones en vigor | Alcance, obligaciones y roles o entidades designados; cada referencia remite a su cláusula, página o sección. | Un cronograma no modifica obligaciones contractuales. Una mención no autoriza a extraer personas ni sus contactos. |
| Cronograma aprobado | Estructura y actividades para formular la propuesta WBS. Para compras, el **inicio de la actividad que necesita el componente o paquete** fija la fecha en obra. | Aprobar el cronograma no aprueba la WBS ni reemplaza sus nodos canónicos. Un conflicto contractual no cambia ninguna fecha por sí solo. |
| Presupuesto aprobado | Partidas e importes de referencia. Puede aportar evidencia de alcance a la propuesta WBS y trazabilidad a los componentes de compra. | Una partida no es un nodo, un componente ni un paquete por sí sola. El plan no edita el presupuesto ni queda limitado por sus filas. |

Cada dato enlazado conserva la revisión aprobada y su localizador: cláusula, página, sección, fila o actividad. Una revisión propuesta no cambia las vistas aprobadas. Tras aprobar una revisión nueva, se reevalúan los enlaces y cálculos afectados y se conserva el historial. Si un enlace es ambiguo o queda obsoleto, se pide revisión. No se cambia de fuente sin indicarlo ni se presenta como «en plazo» algo que no se puede evaluar.

## Diseño propuesto

### WBS: propuesta de C2Pro y aprobación humana

Hay una sola WBS canónica por proyecto, con raíz implícita e identidad estable según [ADR-025](ADR-025-canonical-project-controls-wbs-backbone.md) y [ADR-029](ADR-029-wbs-governance-identity-baseline.md). C2Pro propone la WBS usando el **cronograma, el alcance del contrato y el presupuesto aprobados**, y explica para **cada nodo** de qué fuente y referencia sale. Puede mostrar varias evidencias por nodo. Las actividades y las partidas siguen siendo entidades de sus fuentes: se enlazan, no se convierten automáticamente en nodos.

El usuario puede aceptar toda la propuesta, seleccionar solo una parte o editarla. El flujo de cambios gobernado de [ADR-029](ADR-029-wbs-governance-identity-baseline.md) y [ADR-030](ADR-030-wbs-intelligence-proposals-qualification-profiles.md) aplica únicamente el árbol exacto y válido que apruebe el usuario. Si se elige una parte, los nodos que queden fuera no se aplican; se resuelven los vínculos de jerarquía que necesite la parte seleccionada, sin añadir silenciosamente lo que no se eligió. Una edición queda identificada como tal y no hereda evidencias que ya no la respaldan. Si existía una WBS aprobada, sigue siendo la canónica hasta que se apruebe el cambio. La IA no aprueba ni escribe el árbol operativo.

La vista distingue **partida sin actividad**, **actividad sin partida** y **alcance contractual sin nodo**, con referencias legibles. Cuando no hay fuentes aprobadas suficientes, se muestra «no evaluado». No se muestran identificadores internos.

### Paquetes de compra y estrategias de contratación

El **usuario define los paquetes de compra**, con ayuda de propuestas de la IA, y los relaciona con el alcance de la WBS. No tiene que copiar el desglose del presupuesto. Una partida se puede descomponer, por ejemplo, en suministro e instalación, y agrupar sus componentes de acuerdo con cómo se contratarán. Cada componente registra su propia estrategia:

- **Suministro propio**.
- **Subcontrata con suministro**.
- **Subcontrata solo montaje**.

Se conserva la trazabilidad al presupuesto de origen cuando esté disponible. Una partición no modifica el importe original ni autoriza contarlo entero en varios componentes; si se reparten cantidades o importes, se muestra el reparto con su referencia y se evita duplicarlo. Las propuestas de la IA no crean compromisos, pedidos ni adjudicaciones. El plan y el Excel muestran el mismo desglose, estado de confirmación, fechas, alertas y evidencias legibles.

### Fecha en obra y plazos por paquete

La **fecha en obra** viene del **inicio de la actividad del cronograma aprobado que necesita el suministro o trabajo**. El comprador ve la actividad y la revisión de origen. Si no se sabe cuál es la actividad que lo necesita, se pide resolver el enlace y no se inventa una fecha. La IA avisa si la fecha choca con una obligación del contrato aprobado, mostrando ambas referencias para revisión. El aviso no cambia la obligación ni la fecha aprobada.

**No hay plazos fijos ni tabla de plazos por categoría.** Por paquete se guardan el plazo de fabricación, el Incoterm, el transporte, la inspección o FAT (prueba de aceptación en fábrica) y aduanas cuando apliquen, y los tiempos de petición de ofertas y adjudicación. El Incoterm indica qué tramos o responsabilidades aplican, no es una duración. Se distinguen los pasos que no aplican de los que carecen de dato.

Se calcula hacia atrás desde la fecha en obra: el recorrido aplicable de fabricación, inspección/FAT, transporte y aduanas permite obtener el límite de adjudicación; los tiempos de petición de ofertas y adjudicación permiten obtener el límite para iniciar la petición. El cálculo debe respetar el orden y los solapes respaldados de esos pasos, sin sumar dos veces la misma espera. No se aplican valores fijos a ninguno. Si faltan datos para obtener un límite fiable, se explica el motivo y no se trata como fecha confirmada.

| Estado | Cómo se usa |
| --- | --- |
| Estimado por IA | La duración o fecha se marca como estimación y se muestra su fuente. Puede informar una previsión identificada como tal. No se confirma sola ni se presenta como compromiso. |
| Confirmado por el usuario | El usuario acepta una estimación o introduce un dato. El plan conserva la confirmación y la distingue de una confirmación del proveedor. |
| Fecha confirmada por el proveedor | Con evidencia de la confirmación se actualiza el plan y se conserva el valor previo con su origen. Se vuelven a evaluar fechas y alertas con el motor de Fase 1. No equivale a haber recibido ni aceptado el suministro. |

La marca de plazo largo sigue siendo una señal de planificación, no un valor por categoría. No se fija un corte en este ADR ni se pide una tabla: mientras no haya criterio acordado, se muestra el plazo del paquete y el margen respecto a la fecha en obra, sin etiquetarlo por un corte inventado.

### Registro contractual y RACI

El registro extrae **roles y entidades designados en el contrato, no personas**. Por ejemplo: coordinación de seguridad y salud, calidad, dirección facultativa, laboratorio, entidad de control o tercera parte. Cada entrada incluye su referencia contractual; si la cita contiene datos personales se muestra una versión segura, con el localizador original. La extracción solo usa el contrato aprobado con salida segura de N2. Si no puede verificarse, se detiene: no recurre a texto sin anonimizar. No guarda ni sugiere datos personales extraídos ni los incorpora a trazas o exportaciones de extracción. El usuario autorizado puede asignar opcionalmente una persona al rol; cualquier dato de contacto lo introduce o edita el usuario. La asignación manual es un dato separado, sujeto a permisos del proyecto y fuera de la entrada de IA.

La decisión D6 se conserva: una fila por **paquete de la WBS** o por **obligación contractual clave**, con **R** (ejecuta), **A** (responde), **C** (se consulta) e **I** (se informa), y **exactamente un A** por fila válida. Una propuesta incompleta puede verse como borrador, pero la interfaz debe explicarlo y el servidor no deja guardar una fila operativa sin A o con más de un A. La IA no decide las asignaciones y una revisión de fuente nueva no las cambia en silencio.

## Alertas de Fase 1 e indicador de compras

Se reutilizan la evaluación por fecha de corte, el escalado y el ciclo de vida de [Fase 1](../../runbooks/journey-v1-pilot-deadline-escalation.md). Compras aporta alertas con su propia procedencia, sin escribir una fecha de compra como plazo contractual. El límite de petición de ofertas alimenta el escalado. Se mantienen las dos señales de C4: **límite de petición de ofertas vencido sin adjudicación** y **llegada a obra inviable** según la previsión o la confirmación disponible. La señal distingue una estimación de una fecha confirmada y no desaparece por falta de datos. Un cambio confirmado por el usuario o por el proveedor, o una revisión aprobada del cronograma, recalcula las señales; se conserva su historial sin duplicados.

**Compras en plazo** muestra el porcentaje de paquetes que van bien para su fecha en obra y señala los paquetes que ponen en riesgo un hito, con enlace a la actividad o hito y el motivo. En el piloto se muestra **en el Plan de compras y en Alertas**. Como criterio de lectura para la revisión final, se propone mostrar el numerador, el denominador y cuántos paquetes no se pueden evaluar. Un paquete solo cuenta como en plazo cuando su previsión o fecha confirmada es compatible con la fecha en obra; sin evidencia no se trata como en plazo ni como atraso confirmado. La falta de enlace no demuestra que no haya riesgo para un hito.

El indicador **no cambia la fórmula, los topes ni la compuesta de [Salud](ADR-036-full-health-b10.md)**. No se incorpora en el piloto como dimensión nueva ni como puntuación de Entregables. Las alertas de compra explican un riesgo operativo y no se convierten en atrasos de aceptación.

## Decisiones para Jesús: versión revisada

Resumen de la respuesta del 23/12/2026 incorporada al ADR. D6 queda aprobada tal cual; el **documento completo sigue pendiente de una última aprobación expresa**. No se solicita una tabla adicional de plazos por categoría.

| Decisión | Texto incorporado para la última revisión |
| --- | --- |
| **D1 · WBS canónica** | C2Pro propone nodos desde el cronograma, el alcance contractual y el presupuesto y explica la evidencia de cada nodo. El usuario acepta todo, selecciona una parte o edita, y lo que aprueba pasa a ser la única WBS canónica. |
| **D2 · Cómo se compra** | El usuario define paquetes con ayuda de IA, sin depender de la granularidad del presupuesto. Puede dividir una partida en componentes y asignar a cada uno suministro propio, subcontrata con suministro o subcontrata solo montaje. |
| **D3 · Fecha en obra** | Se toma del inicio de la actividad que necesita el suministro o trabajo en el cronograma aprobado. La IA avisa de conflictos con obligaciones del contrato. Se retira la tabla de plazos por categoría. |
| **D4 · Plazos y confirmación** | No hay plazos fijos. Se registran los tiempos y condiciones por paquete, con FAT y aduanas si aplican. La IA estima con fuente y etiqueta; el usuario confirma. Las fechas confirmadas por el proveedor actualizan el plan y recalculan alertas con el motor de Fase 1. |
| **D5 · Roles y entidades** | Se registran los roles y entidades designados en el contrato con evidencia, no personas. Asignar una persona concreta queda como acción manual y opcional del usuario. |
| **D6 · RACI (sin cambios)** | Por paquete de la WBS y por obligación contractual clave, roles R, A, C e I y un único A por fila válida. |
| **D7 · Compras en plazo** | Porcentaje de paquetes que van bien para su fecha en obra y señal de paquetes que ponen en riesgo un hito. En el piloto se muestra en el Plan de compras y Alertas, sin cambios en la fórmula de Salud. |

## Orden y criterios de entrega

1. **A1 → A2**, con **B1 y B2 en paralelo**. A1 atiende el G5 de T3/T4. A2 espera la fusión de #1450 y cubre en integración A aprobada → C propuesta → C aprobada, con recálculo de Plazos y Salud y exclusión motivada del hito de la cláusula 3.2. B1 y B2 son entregas separadas.
2. Después, **A3 → A4 → A5 → A6 y B3**, según el paquete de trabajo. B3 son esquemas con datos simulados: árbol y cobertura, compras y alertas, registro de roles y entidades con su matriz. No es código de producto y puede solaparse con la revisión de B2 conforme al paquete.
3. **Solo tras la aprobación expresa de Jesús de la versión revisada:** **C1 → C2 → C3 → C4 → C5**. Una rama y una PR por tarea contra `integration/journey-v1`, sin forzar push. Actions, Codecov ≥ 80 % cuando hay líneas medibles y SonarCloud, sin bajar umbrales. G5 revisa, G2 fusiona.

| Entrega | Prueba mínima antes de revisión |
| --- | --- |
| **C1 · WBS enlazada** | Gate 0 sintético con fuentes aprobadas: evidencia por nodo, selección parcial o edición antes de aprobar, árbol único, tres huecos de cobertura, y ninguna escritura canónica causada por una propuesta. |
| **C2 · Plan de compras** | Paquete definido por el usuario con partida dividida y estrategia por componente; fecha en obra enlazada al inicio de actividad; tiempos por paquete, evidencia de estimación y confirmaciones diferenciadas; Excel y caso atrasado. |
| **C3 · Registro y RACI** | Roles y entidades designados con cita segura y sin extraer personas; asignación manual opcional; rechazo de cero o dos A en una fila operativa y aislamiento RLS en PostgreSQL. |
| **C4 · Compras, cronograma y alertas** | Aviso de conflicto con obligación, dos reglas de alerta y recálculo tras confirmación del proveedor. Indicador con casos en plazo, riesgo de hito y dato pendiente en Plan de compras y Alertas, sin alterar Salud. |
| **C5 · Demostración** | Guion en `docs/runbooks/` para G2: subir y aprobar tres fuentes sintéticas y ver propuesta y WBS aprobada, plan, alertas e indicador, registro y RACI. |

Solo se usan datos sintéticos; nunca se suben documentos reales. Cualquier tabla nueva requiere RLS con pruebas en PostgreSQL; la numeración de migraciones se comprueba en Alembic y su espejo en Supabase. Cada entrega lleva `c2pro-implementation-result-v1` y capturas si cambia la interfaz.

**Bloqueo:** hasta que Jesús apruebe esta versión no empieza el código de producto de Fase 2. Un CI verde o una revisión técnica no equivalen a su aprobación. Esta PR no cambia producto, interfaz, API, tablas, migraciones, umbrales ni reglas de CI.
