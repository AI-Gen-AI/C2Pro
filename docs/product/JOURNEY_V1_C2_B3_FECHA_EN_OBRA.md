# B3 · Compras: consultar la fecha necesaria en obra (C2, corte 1)

En la tarjeta del paquete, entre **Estado de compra** y **Componentes**:

1. **Consultar fecha necesaria en obra** abre la consulta y busca las actividades con un enlace humano vigente al nodo de la WBS aprobada. No preselecciona ninguna.
2. **Actividad enlazada** muestra primero el nombre de la actividad y deja la fila como evidencia secundaria. **Comprobar fecha** verifica la actividad seleccionada contra el cronograma aprobado vigente.
3. Si la fuente se verifica, se muestra su fecha de inicio, junto con la referencia de actividad y la fila. Si no se puede verificar, se muestra «Fecha no disponible» y no se sustituye por otra actividad ni por la fecha de fin.

La consulta es de solo lectura, también para un usuario con permiso de lectura. No guarda la selección ni modifica el paquete o su estado. Si se cierra la consulta, cambia la actividad o se reasigna el nodo, se descarta el resultado anterior. Guardar el vínculo queda para el corte 2.

Estados que debe cubrir la pantalla: consulta cerrada (sin petición), carga, sin actividades verificables, error recuperable, hasta 20 enlaces recientes (con aviso de lista potencialmente incompleta), fecha verificada y fecha no disponible. El límite se aplica a los enlaces del nodo y de la línea base antes de verificar la evidencia.

Capturas con un paquete sintético, obtenidas en Chrome a partir del componente de Compras, con respuestas HTTP sintéticas:

| Escritorio · fecha verificada | Móvil · fuente no verificable |
| --- | --- |
| [Ver captura](../assets/procurement/c2-corte1-b3-desktop.png) | [Ver captura](../assets/procurement/c2-corte1-b3-movil.png) |
