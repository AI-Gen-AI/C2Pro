# B3 · Plan de compras y cobertura por WBS

Las capturas muestran el componente real en navegador con datos sintéticos de prueba, no un despliegue ni fechas persistidas. En esta PR el lector solo recupera paquetes, historial de estado y WBS aprobada de la base de datos. Si aún no hay un límite confirmado, aparece «Sin fecha confirmada» y el plazo queda sin evaluar.

- [Escritorio](../assets/procurement/c2-plan-b3-desktop.png)
- [Móvil](../assets/procurement/c2-plan-b3-movil.png)

En el ejemplo, COM-03 aparece antes de COM-02: su límite del 24 de diciembre ya pasó. «Estado de compra» se muestra separado de «Plazo». El filtro usa el nodo exacto de la WBS aprobada. Al abrir Instalaciones, el primer límite figura como «Vencido» y no hay columnas de recuentos. Apoyos queda «Pendiente»; Instalaciones está «En curso».

El corte mantiene la consulta de fecha en obra como vista previa. No guarda cambios de fecha, actividad, plazos ni importes, no introduce enlaces múltiples y no cambia el motor contractual ni Salud.
