# ADR-037: Fase 2, WBS enlazada, plan de compras y stakeholders/RACI

**Estado:** Propuesto, pendiente de aprobación expresa de Jesús. Esta PR es solo de documentación. No autoriza código de producto de Fase 2.

**Fecha:** 2026-12-23

**Alcance:** Fase 2 de Journey v1 en `integration/journey-v1`.

## Contexto y límites

La Fase 1 ya define cómo aprobar contratos, cronogramas y presupuestos y cómo explicar plazos y Salud. La Fase 2 usa esas mismas fuentes para responder tres preguntas del comprador: qué trabajo cubre cada partida o cláusula, qué tiene que comprar y para cuándo, y quién responde por cada paquete u obligación. No vuelve a aprobar documentos, no crea otro presupuesto ni otro cronograma y no añade una segunda WBS.

Este ADR propone una decisión de producto, no certifica capacidades desplegadas. El inventario B1 se verifica y se entrega aparte. La revisión de arquitectura sobre `78739fec` distingue estas piezas:

- [N5](../../../apps/api/src/analysis/adapters/graph/nodes.py) aporta extracción y evidencia al estado del grafo; no escribe el árbol canónico. C1 usa el cronograma aprobado y el flujo de cambios WBS para obtener autoridad, no la salida de N5 como árbol publicado.
- [N6 y N7](../../../apps/api/src/analysis/adapters/graph/nodes_extended.py) producen propuestas en el estado del grafo. N6 puede caer a texto sin anonimizar si no recibe texto anonimizado; esa ruta, por sí sola, no acredita que lea solo contratos aprobados ni que cumpla la privacidad de C3. El flujo propuesto se detiene si no puede verificar la aprobación de la fuente y la salida segura de N2; no usa el texto original como sustituto. N7 depende de las salidas de N5 y N6 y no sustituye el [flujo de RACI persistente](../../../apps/api/src/stakeholders/adapters/http/raci_router.py), que debe respetar sus propias reglas.
- El [endpoint de planificación de compras](../../../apps/api/src/procurement/adapters/http/router.py) no es el plan de C2: el [adaptador actual de instantáneas](../../../apps/api/src/procurement/adapters/persistence/snapshot_repository.py) devuelve un artículo de ejemplo con un plazo fijo, no lee las fuentes aprobadas. B1 no encontró un plan de paquetes persistente ni una pantalla dedicada en el recorrido actual. Los servicios de presupuesto y BOM son piezas distintas que pueden evaluarse para reutilización; ni sus registros ni los resultados de ejemplo crean paquetes de compra aprobados.

## Fuentes y autoridad

| Fuente aprobada | Dato que aporta | Lo que no autoriza |
| --- | --- | --- |
| Contrato y modificaciones en vigor | Cláusulas de alcance, obligaciones clave y partes o entidades nombradas, cada una con cita y página o sección. Las fechas contractuales conservan su fuente contractual. | Una fecha de cronograma no modifica el contrato. Una mención no autoriza a importar datos de contacto ni a asignar responsabilidades. |
| Cronograma aprobado | Jerarquía de actividades resumen para proponer el árbol; actividades vinculadas y fecha en obra respaldada por una actividad identificable. | Aprobar el cronograma no aprueba la WBS ni reemplaza sus nodos aprobados. Una revisión propuesta no recalcula la vista aprobada. |
| Presupuesto aprobado | Partidas, alcance e importes del presupuesto referenciados al nodo y al paquete de compra. | El plan no crea otra partida ni edita el importe de origen. Una partida presupuestaria no es un nodo ni un artículo de BOM por sí sola. |

Cada enlace conserva la revisión aprobada y su localizador verificable (página, cláusula, fila o actividad). Se distinguen línea base y previsión, y propuesta y aprobación. Al aprobar una nueva revisión se reevalúan los enlaces y los cálculos afectados, sin alterar el historial. Si el enlace queda obsoleto o ambiguo, se pide revisión; si falta un dato, se muestra el motivo. Nunca se elige otra fuente a escondidas ni se convierte «sin datos» en cero o en verde.

## Diseño propuesto

### WBS enlazada

Una sola WBS canónica por proyecto, con raíz implícita e identidad estable según [ADR-025](ADR-025-canonical-project-controls-wbs-backbone.md) y [ADR-029](ADR-029-wbs-governance-identity-baseline.md). Se propone el primer árbol a partir de las **actividades resumen** de la revisión aprobada del cronograma. Las actividades que no son de resumen se enlazan como actividades; no se convierten automáticamente en nodos. La propuesta entra en el cambio gobernado existente ([ADR-029](ADR-029-wbs-governance-identity-baseline.md) y [ADR-030](ADR-030-wbs-intelligence-proposals-qualification-profiles.md)): una persona revisa, edita y aprueba. Se conserva una WBS aprobada previa hasta que se apruebe un cambio explícito; una nueva revisión del cronograma puede proponer una reconciliación, no sobrescribir el árbol.

Las partidas y las cláusulas de alcance se enlazan a nodos con su evidencia, sin copiar su contenido como dato editable. El comprador ve tres huecos distintos: **partida sin actividad**, **actividad sin partida** y **alcance contractual sin nodo**. Si faltan fuentes aprobadas, la cobertura se muestra como no evaluada, no como ausencia de huecos. La interfaz muestra nombres, códigos de negocio y referencias legibles, no identificadores internos.

### Plan de compras

Un **paquete de compra** agrupa partidas del presupuesto aprobado bajo un nodo de la WBS. Tipos: **equipo principal, material, subcontrato y servicio**. Los estados y parámetros de compra se gestionan en el paquete; las partidas, su importe y la actividad que fija la fecha en obra mantienen su fuente. El plan incluye fechas, estado, marca de suministro de plazo largo, alertas y exportación Excel con las mismas referencias y criterios que la vista. No envía ofertas ni adjudica automáticamente.

- **Fecha en obra:** fecha respaldada por la actividad enlazada del cronograma aprobado. Si hay varias candidatas sin una relación inequívoca, se pide resolver el enlace y no se adivina la fecha.
- **Límite de adjudicación** = fecha en obra − plazo de entrega.
- **Límite para pedir ofertas** = fecha en obra − plazo de entrega − plazo de evaluación y adjudicación.
- **Plazo de entrega:** valor inicial por categoría de la tabla que entregue Jesús, con modificación por paquete. Se conserva el origen del valor y se recalculan las fechas al editarlo.
- **Evaluación y adjudicación:** se proponen cuatro semanas para equipo principal y dos para material. Son tiempos de evaluación y adjudicación, **no** de entrega. No se inventan valores para subcontrato o servicio. Si falta un valor necesario, no se publica un vencimiento ni un estado «en plazo».

Como criterio inicial de cálculo se proponen fechas de calendario, una semana de siete días y el mismo corte de fecha del motor de Fase 1; no se desplaza una fecha por fines de semana o festivos sin una regla aprobada. Ejemplo sintético con los plazos de entrega definidos solo para la prueba: un equipo debe estar en obra el 30/06/2027, el plazo de entrega es de 21 días y se reservan cuatro semanas para evaluar y adjudicar. Se debe adjudicar a más tardar el 09/06 y pedir ofertas a más tardar el 12/05.

### Registro de stakeholders y RACI

El registro propone partes del contrato, ingeniero o dirección facultativa, subcontratistas nombrados y organismos, con su rol y evidencia de la revisión aprobada. Si el nombre identifica a una persona, se usa el rol o una referencia anonimizada a partir de N2. No se recuperan, sugieren ni guardan contactos extraídos del contrato, ni texto personal sin anonimizar en citas, resultados de extracción, trazas o exportaciones de esa extracción. Se conserva el localizador original y, cuando haga falta mostrar un fragmento, se usa texto seguro. El contacto es un dato separado, introducido o editado por el usuario autorizado, con acceso por organización/proyecto y sin incorporarlo a entradas de IA.

Una fila de RACI representa un **paquete de la WBS** o una **obligación contractual clave**. Roles: **R** ejecuta, **A** responde por la fila, **C** es consultado e **I** es informado. Puede haber propuestas incompletas, pero una fila válida exige **exactamente un A**: la interfaz lo explica y el servidor rechaza guardar una fila operativa con cero o con varios A. Si la extracción o el intento de enlace no cumple el control de datos, no se guarda como propuesta operativa; el comprador puede completar el registro autorizado manualmente. N6 y N7 pueden aportar propuestas revisables donde B1 pruebe que encajan; ni la extracción ni un generador sustituyen una decisión humana. Un cambio de revisión señala filas afectadas para revisión sin reasignarlas en silencio.

## Reutilización de alertas temporales y Salud

**Un motor, sin mezclar fuentes.** Se reutilizan la evaluación por fecha de corte, el escalado y el ciclo de vida trazable de la Fase 1. Como punto de partida técnico, el [runbook T6](../../runbooks/journey-v1-pilot-deadline-escalation.md) demuestra el recorrido del plazo contractual y distingue el día de vencimiento del día siguiente. Compras aporta candidatos tipados con su propia procedencia y con el mismo patrón de reevaluación; no escribe plazos de compra como si fueran fechas de cláusulas. Una alerta se identifica por proyecto, paquete y regla y conserva el historial al volver a calcularse, sin duplicados; solo una adjudicación confirmada, un cambio aprobado que elimina la condición u otra evidencia suficiente puede resolverla. La falta de datos no prueba resolución.

C2 aporta la fecha de petición de ofertas al motor para el escalado antes y después del límite. C4 comprueba dos condiciones y conserva su motivo por separado:

1. **Límite de petición de ofertas vencido sin adjudicación.** Si el corte es posterior al límite y no hay adjudicación confirmada, la alerta muestra el límite incumplido y la situación de compra. No se da por cerrada porque se haya pedido oferta. Si coincide con el aviso de escalado, se actualiza la misma alerta y no se duplican tarjetas.
2. **Llegada a obra inviable.** Antes de adjudicar, incluso adjudicando en la fecha evaluada, la entrega más temprana resultante del plazo de entrega supera la fecha en obra; si ya se adjudicó, se contrasta la llegada documentada o la previsión respaldada con esa fecha. Un dato ausente o una fecha no comparable se explica como tal, sin crear un incumplimiento falso.

Ambas aparecen en **Alertas** y alimentan **Salud**. Se recomienda mostrarlas como evidencias diferenciadas de riesgo en **Entregables**, sin una dimensión nueva en el piloto ni cambios a la puntuación, topes, denominador o compuesta de [ADR-036](ADR-036-full-health-b10.md): una entrega de proveedor puede poner en riesgo una aceptación, pero no equivale a una aceptación incumplida. Se reaprovechan procedencia, revisión fijada, corte y motivo visible. No se cuenta dos veces una misma desviación en Plazo y Entregables. Darles peso o añadir una dimensión exige una decisión posterior y calibración aparte.

## Decisiones para Jesús

Cada «sí» acepta la recomendación de esa fila. La tabla inicial solicitada en D3 es un dato adicional que debe entregar Jesús; el «sí» no rellena valores que no ha dado.

| Decisión | Recomendación | Pregunta (sí/no) |
| --- | --- | --- |
| **D1 · WBS canónica** | Partir de las actividades resumen del cronograma aprobado, aplicar la revisión y aprobación WBS existente y enlazar el contrato y el presupuesto al mismo árbol. | ¿Apruebas que las actividades resumen del cronograma aprobado sean el punto de partida de la única WBS canónica, con revisión y aprobación de la WBS antes de aplicarla? |
| **D2 · Paquete de compra** | Agrupar partidas del presupuesto aprobado bajo un nodo WBS, con los cuatro tipos propuestos. | ¿Apruebas definir el paquete como una agrupación de partidas bajo un nodo WBS y usar los tipos equipo principal, material, subcontrato y servicio? |
| **D3 · Plazos de entrega** | Usar tu tabla inicial por categoría, editable por paquete y sin valores inventados. La marca de plazo largo se apoya en un criterio explícito de la tabla. | ¿Apruebas usar como valores iniciales los de tu tabla por categoría y permitir que el usuario cambie el plazo de entrega de cada paquete? |
| **D4 · Fechas y escalado** | Restar el plazo de entrega a la fecha en obra para hallar el límite de adjudicación y restar además evaluación y adjudicación para hallar el límite de petición de ofertas. Empezar con cuatro semanas para equipo principal y dos para material, en semanas de calendario, y escalar con el motor de Fase 1. | ¿Apruebas este cálculo, los valores iniciales de cuatro y dos semanas para evaluar y adjudicar, y que el límite de pedir ofertas use el mismo escalado de alertas? |
| **D5 · Stakeholders y contactos** | Extraer del contrato aprobado las partes, el ingeniero o la dirección facultativa, los subcontratistas nombrados y los organismos; citar el origen, pasar por N2 y dejar los contactos exclusivamente a la entrada manual. | ¿Apruebas extraer esas entidades y sus referencias del contrato sin datos personales sin anonimizar, y que los contactos los introduzca siempre el usuario? |
| **D6 · RACI** | Una fila por paquete WBS o por obligación contractual clave, con R, A, C e I y exactamente un A en toda fila válida. | ¿Apruebas ese alcance de la matriz y exigir un único A por fila? |
| **D7 · Compras en Salud** | Mostrar las dos alertas C4 en Alertas y como evidencias de riesgo en Entregables, sin dimensión nueva ni cambio de puntuación durante el piloto. | ¿Apruebas que las dos alertas aparezcan en Alertas y que Salud las muestre bajo Entregables, sin cambiar las fórmulas del piloto? |

**Dato para D3:** tabla inicial por categoría con unidad, plazo de entrega y criterio de «plazo largo». Si también quieres un valor inicial de evaluación y adjudicación para subcontratos o servicios, indica esos dos valores. Hasta entonces el sistema pide ese dato para calcular, sin aplicarles los de equipo o material.

## Orden y criterios de entrega

1. **A1 → A2**, con **B1 y B2 en paralelo**: G5 revisa T3/T4; A2 espera la fusión de #1450 y cubre en integración A aprobada → C propuesta → C aprobada, con recálculo de Plazos y Salud y exclusión motivada del hito de la cláusula 3.2. B1 inventaría lo comprobado; B2 entrega este ADR para Jesús.
2. Después, **A3 → A4 → A5 → A6 y B3**, según el paquete de trabajo. B3 es diseño de pantallas con datos simulados, no código de producto: árbol y cobertura, compras y alertas, registro y matriz. Puede solaparse con la revisión de B2 conforme al paquete.
3. **Solo tras la aprobación expresa de Jesús:** **C1 → C2 → C3 → C4 → C5**. Una rama y una PR por tarea contra `integration/journey-v1`, sin forzar push; Actions, Codecov ≥ 80 % cuando hay líneas medibles y SonarCloud sin bajar umbrales. G5 revisa, G2 fusiona.

| Entrega | Prueba mínima antes de revisión |
| --- | --- |
| **C1 · WBS enlazada** | Gate 0 sintético desde fuentes aprobadas: árbol único, aprobación WBS, enlaces con evidencia y los tres huecos; una revisión propuesta no cambia los resultados aprobados. |
| **C2 · Plan de compras** | Caso sintético con edición del plazo, paquete atrasado y uno sin dato suficiente; coherencia entre vista, escalado y Excel; marcas de plazo largo según el criterio aprobado. |
| **C3 · Stakeholders y RACI** | Extracción con cita anonimizada, contacto manual, rechazo de cero o dos A en una fila operativa y aislamiento RLS comprobado en PostgreSQL; no se persisten datos personales sin anonimizar procedentes de extracción. |
| **C4 · Compras y cronograma** | Probar el día del límite y el siguiente, adjudicado y pendiente, llegada imposible y dato ausente; Alertas y Salud apuntan a la misma evidencia y no alteran la puntuación de ADR-036. |
| **C5 · Demostración** | Guion en `docs/runbooks/` para G2: subir y aprobar tres fuentes sintéticas y verificar WBS, plan con alertas y RACI en el piloto. |

Solo se usan datos sintéticos; nunca se suben documentos reales. Cualquier tabla nueva requiere RLS con pruebas en PostgreSQL; la migración se numera comprobando el head de Alembic y su espejo en Supabase. Cada entrega incluye `c2pro-implementation-result-v1` y capturas si cambia la interfaz. B2 no cambia interfaz, API, tablas, migraciones, umbrales ni reglas de CI.

## Alternativas descartadas en la propuesta

- Crear una WBS de compras, copiar las actividades del cronograma como nodos operativos o publicar un árbol sin aprobación: perdería la autoridad única y la trazabilidad de los cambios.
- Crear un plan con partidas o fechas editables por duplicado: desincronizaría el comprador de las fuentes aprobadas. Los parámetros de compra se editan; la fuente se referencia.
- Crear otro motor de alertas o convertir un riesgo de proveedor en una penalización automática de Salud: duplicaría señales y cambiaría el significado de Entregables.
- Cargar contactos extraídos o dar por válida una RACI autogenerada: convertiría sugerencias y datos personales en registros operativos sin decisión humana.

**Bloqueo de implementación:** hasta que Jesús apruebe este ADR no comienza C1 ni ninguna otra entrega de código de producto de Fase 2. Un CI verde o una revisión técnica no equivalen a esa aprobación.
