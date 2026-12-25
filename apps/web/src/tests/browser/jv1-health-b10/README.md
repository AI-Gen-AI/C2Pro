# Salud B10: prueba local de presentación

Test Suite ID: `TS-WEB-JV1-T4-HEALTH`

Desde `apps/web`, con las dependencias del repositorio instaladas:

```sh
pnpm exec playwright install chromium
pnpm exec playwright test -c src/tests/browser/jv1-health-b10/health-b10.playwright.config.ts
```

`T4_SCREENSHOT_DIR` permite guardar tres capturas de los estados verificados. Si se quiere usar Chrome ya instalado, se puede ejecutar con `T4_BROWSER_CHANNEL=chrome`.

Vite sirve una página de pruebas local. MSW responde al cliente de Salud que ya usa la aplicación. `t3-mixed-example.json` es la muestra sintética de serialización de T3, commit `2a164bb9`. `schedule-missing.json` y `cost-partial.json` sustituyen solo su dimensión en los casos de error. La vista usa el componente que monta la pestaña real Salud y el cliente HTTP que usa la aplicación. Si no llega `b10`, se conserva la vista anterior; si llega pero no se puede leer, se conserva lo verificado y se explica el problema sin mostrar cifras. No se conecta con el backend ni requiere iniciar sesión. La prueba reutiliza la cobertura de riesgos y la evidencia del documento sin sustituir sus componentes.

Los tres casos se han validado contra `B10Report` de T3 `949a467b`. Queda pendiente verificar la respuesta de T3 en una prueba real autenticada con fuentes autorizadas. También queda pendiente un destino de captura o revisión del registro de aceptación de entregables; la maqueta no simula que exista.

## Comprobación para G2 tras la integración

No usar datos reales. Para revisar la PR, comprobar Actions y SonarCloud sobre su HEAD exacto, Codecov patch ≥ 80 % si hay líneas medibles (N/A si no las hay) y el CUMPLE de G5 sobre ese HEAD. Para plantear un despliegue, las Actions del SHA exacto de integración deben estar en verde, incluido Python 3.12. Sonar en integración no bloquea ese despliegue. G2 decide y ejecuta la fusión y el despliegue.

1. En un proyecto sintético autenticado, usar el contrato EPC aprobado, una referencia de cronograma aprobada y una previsión validada, presupuesto contratado y previsión en revisiones separadas y el registro de aceptación vinculado. Documentos cargados no equivalen a aprobaciones; si falta una fuente autorizada, registrar el bloqueo y no sustituirla por una carga ordinaria.
2. Abrir **Salud** y cotejar las cuatro tarjetas con la respuesta del proyecto y el contrato generado. Abrir las explicaciones: fechas contractuales frente a las previstas o reales, importes, exclusiones, pesos, evidencia y topes. La Salud global v0 y los riesgos verificados y pendientes deben seguir siendo independientes.
3. Repetir con los casos negativos del entorno de prueba: sin cronograma, previsión caducada, Excel parcial, total de previsión ausente, monedas distintas y registro de aceptación ausente. Revisar que no aparezcan cifras antiguas, ceros de sustitución, comparaciones de subtotales ni vínculos a pantallas inexistentes. El caso de cronograma ausente sí debe llevar a **Documentos**.
4. Adjuntar el HEAD, el proyecto sintético empleado, los casos ejecutados y la evidencia de navegador al informe de QA. Si algún origen autorizado todavía no existe, dejar el caso sin validar y explicar qué aprobación o registro falta.
