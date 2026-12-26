# B3 · Alertas de compras en el proyecto

Boceto verificado en el componente React con datos sintéticos; no consulta ni modifica el piloto.

- En **Alertas**, la sección de Compras queda separada de los plazos contractuales.
- Cada tarjeta identifica el paquete, el hito, su fecha y la actividad enlazada. El plazo de lanzamiento y la fecha en obra no se sustituyen entre sí.
- Los avisos más urgentes aparecen primero. Una fecha de proveedor se distingue de una previsión y no demuestra recepción.
- El aviso por falta de datos se conserva aunque haya otros paquetes evaluables. Una consulta en curso o con error no aparece como ausencia de alertas.
- En escritorio hay dos columnas. En móvil las tarjetas ocupan todo el ancho y el texto pasa de línea sin desplazar horizontalmente la página.

## Escritorio, 1120 × 680

![Panel de alertas de compras, con dos tarjetas por fila, banda de plazo, fecha y actividad](assets/c4-alertas/c4-alertas-escritorio.png)

## Móvil, 390 × 844

![Panel de alertas de compras en una columna, con las fechas y los avisos completos](assets/c4-alertas/c4-alertas-movil.png)

El panel no se monta en la pantalla operativa hasta conectar la lectura de datos guardados. El navegador presenta las alertas evaluadas por el servidor y no calcula bandas ni inventa fechas.
