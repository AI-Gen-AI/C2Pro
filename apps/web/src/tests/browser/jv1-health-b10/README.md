# Salud B10: prueba local de presentación

Test Suite ID: `TS-WEB-JV1-T4-HEALTH`

Desde `apps/web`, con las dependencias del repositorio instaladas:

```sh
pnpm exec playwright install chromium
pnpm exec playwright test -c src/tests/browser/jv1-health-b10/health-b10.playwright.config.ts
```

`T4_SCREENSHOT_DIR` permite guardar tres capturas de los estados verificados. Si se quiere usar Chrome ya instalado, se puede ejecutar con `T4_BROWSER_CHANNEL=chrome`.

Vite sirve una página de pruebas local. MSW responde al cliente de Salud que ya usa la aplicación. `t3-mixed-example.json` es la muestra sintética de serialización de T3, commit `2a164bb9`. `schedule-missing.json` y `cost-partial.json` sustituyen solo su dimensión en los casos de error. La vista usa el mismo adaptador que podrá recibir el resultado de la ruta real; todavía no lo activa en la aplicación. No se conecta con el backend, no cambia la ruta de Salud y no requiere iniciar sesión. La prueba reutiliza la cobertura de riesgos y la evidencia del documento sin sustituir sus componentes.

El paso pendiente es conectar la ruta de Salud con el contrato generado y verificar la respuesta de T3 en integración. También queda pendiente un destino de captura o revisión del registro de aceptación de entregables; la maqueta no simula que exista.
