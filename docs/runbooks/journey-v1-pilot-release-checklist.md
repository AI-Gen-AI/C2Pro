# Journey V1: lista de comprobación del despliegue piloto

> **HOLD.** G2 ejecuta un solo despliegue piloto, después de fusionar [#1438](https://github.com/AI-Gen-AI/C2Pro/pull/1438) y [#1442](https://github.com/AI-Gen-AI/C2Pro/pull/1442), con GO de L0. Solo una autorización expresa puede cambiar ese orden. Esta lista no concede GO ni acredita el estado del entorno.
>
> **Clerk real se comprueba en el piloto después del despliegue.** Antes de fusionar #1438 bastan Vitest/MSW, el CI completo aplicable y CUMPLE de G5. Una prueba con mocks no acredita Clerk real.

Esta lista complementa el [runbook operativo del piloto](./journey-v1-pilot.md) y la [autoridad de migraciones](./RUNBOOK_DATABASE_MIGRATION_AUTHORITY_2026-03-19.md). Si hay una discrepancia operativa, resolverla con G2/L0 antes de actuar.

## 1. Antes de fusionar #1438 y #1442

- [ ] Releer ambas PR y `integration/journey-v1`. Confirmar que la base contiene [#1437, Plazos API](https://github.com/AI-Gen-AI/C2Pro/pull/1437) (`968bd199`, Plazos `_0002` y `_0003`) y [#1444, fallos de procesamiento](https://github.com/AI-Gen-AI/C2Pro/pull/1444) (`545645c7`). Fusionado no significa desplegado.
- [ ] #1438: comprobar Vitest/MSW para el candidato exacto. #1442: comprobar Alembic `20261220_0004` sobre `20261220_0003`, su espejo `20261220000400_budget_forecast.sql`, un solo head y las pruebas de PostgreSQL desde cero y desde `_0003`.
- [ ] Para cada HEAD vigente, conservar Actions completo aplicable, Codecov patch ≥80 % y SonarCloud verde del mismo SHA. Una insignia verde de un commit anterior no vale. Sin evidencia exacta, mantener HOLD y pedir al responsable que compruebe o relance el análisis sobre el mismo SHA; no añadir commits para despertar el check.
- [ ] Obtener CUMPLE de G5 para cada HEAD vigente. G2 verifica evidencias y coordina las fusiones con L0. Si cambia un HEAD, revalidar los checks y la revisión afectados. Tras ambas fusiones, verificar el CI integrado de la composición final antes de confirmar la ventana.

**Referencia histórica, no autorización:** al 22/12/2026, 11:31 CET, #1438 (`de56be8e`) tenía Actions 8/8 aplicables y Codecov patch 91,76 %; #1442 (`63ded272`) tenía Actions 20/20, Codecov patch 82,99 % y un head de Alembic. Ambas seguían abiertas, sin SonarCloud verde de esos SHA ni CUMPLE final de G5 acreditados. Véanse [evidencia #1438](https://github.com/AI-Gen-AI/C2Pro/pull/1438#issuecomment-7942248177) y [evidencia #1442](https://github.com/AI-Gen-AI/C2Pro/pull/1442#issuecomment-7942236382). El requisito de Clerk previo a la fusión que figure en informes anteriores queda sustituido por la sección 3.

## 2. Antes de la única ventana piloto

- [ ] Obtener GO según el runbook y confirmar alcance y ventana con G2/L0. Anotar SHA final de integración, SHAs/imágenes que se servirán en API/worker/web y último despliegue sano por componente. Revisar que la composición incluye #1437, #1444, #1438 y #1442. No sumar otras PR o trabajos automáticamente.
- [ ] Confirmar con G2 el destino piloto aislado autorizado para API, worker y web. Comprobar que API y worker apuntan al PostgreSQL correcto. En solo lectura, registrar revisión efectiva, estado de tablas y deriva. En PostgreSQL desechable, ensayar desde ese punto hasta 20261220_0004, con un solo head y RLS. Si sigue en _0001, la cadena esperada es _0001 → _0002 de Plazos → _0003 de Plazos → _0004 de Presupuesto; no usar la _0002 original de Presupuesto.
- [ ] Verificar backup externo protegido antes de desplegar y antes de un eventual rollback: pg_dump en formato custom, pg_restore --list, salida cero, tamaño no nulo, permisos y ubicación. Sin backup verificable, GO o certeza de entorno/esquema, parar. No publicar dumps, DSN, secretos ni contratos reales.
- [ ] Mantener imagen uat, comandos de inicio y configuración autorizada. No disparar autodespliegue al preparar variables. Alembic es la única autoridad de las migraciones de aplicación y se ejecuta durante el arranque del API; el espejo Supabase es de paridad, no un segundo canal de aplicación. No ejecutar migraciones a mano. No habilitar producción, trabajadores nuevos ni override de fecha persistente.

## 3. Después del despliegue: verificar antes de aceptar

- [ ] Confirmar SUCCESS, SHA efectivo de API/worker/web, health HTTP 200, logs de arranque, revisión final _0004 y preflight de solo lectura del runbook. En el runtime, comprobar que maintenance está disponible para Plazos. Si falla preflight/configuración, detener la aceptación y las operaciones facturables y corregir antes de seguir. El runbook solo contempla rollback con L0 ante fallo de arranque o health: confirmar destino compatible y backup; no degradar ni restaurar automáticamente la BD.

### Plazos #1438: E2E real con Clerk

- [ ] Instinct ejecuta Playwright con `@clerk/testing` y G2 verifica la evidencia. Confirmar el piloto aislado, los SHA efectivos de web y API que incluyan los candidatos integrados, el esquema previsto y el proyecto sintético. Usar una cuenta exclusiva de Clerk Development en la organización/tenant sintéticos aprobados y la inyección autorizada mediante GitHub Actions Secrets. No usar el entorno anterior sin validar, datos reales, credenciales por chat ni una identidad personal. Si falta algún recurso, mantener la aceptación pendiente y no promover el piloto.
- [ ] Con la sesión real, comprobar GET/PATCH, cita y página, gravedad contractual y previsión. Confirmar «Validado por C2Pro», «En riesgo según cronograma», «Sin validar», «Vence hoy» y «Vencido sin confirmar». Guardar «En plazo», «En riesgo» y «Cumplido»; exigir comentarios en los dos últimos y comprobar persistencia tras recargar. «En plazo» no rebaja la gravedad ni oculta el vencido. Registrar ejecución, versiones efectivas y resultado, sin credenciales ni identificadores privados.

### Resto de la aceptación

- [ ] T6, solo si se autoriza por separado: G2 ejecuta el guion aislado de [#1445](https://github.com/AI-Gen-AI/C2Pro/pull/1445): 31 → 11 → 4 → 0 días (`LOW` → `MEDIUM` → `HIGH` → `CRITICAL` / «Vence hoy»), después «Vencido sin confirmar». `C2PRO_ALLOW_AS_OF_OVERRIDE=1` solo en el proceso de prueba, nunca con datos reales ni en producción. #1445 no se incluye automáticamente.
- [ ] Presupuesto: comprobar tablas y RLS, edición frente a solo lectura (403 sin escritura), totales contratado/previsión, desviación y localizadores. Cambiar previsión no cambia contratado; monedas distintas no se comparan; una fuente inválida no sustituye la anterior. Confirmar que no se espera un relleno retroactivo de BC3.
- [ ] Fallos: comprobar el aviso en español sin trazas en documento/proyecto, reintento visible solo si el servidor lo admite y sin cola en casos no elegibles. Usar ensayos sintéticos y no iniciar un procesamiento con coste sin su autorización.
- [ ] Registrar por ventana: GO, fecha, composición, referencias de CI/G5/E2E, backup sin datos sensibles, revisión antes/después, resultado por comprobación y responsable. Un fallo funcional detiene la promoción; no autoriza un segundo despliegue ni una reversión automática de la BD.

## Fuera del GO actual

- B12 y [#1440](https://github.com/AI-Gen-AI/C2Pro/pull/1440) están integrados, no acreditados en el piloto. Si están en la composición, usar archivos sintéticos para verificar la cita y página original en inglés y la separación EUR/USD. La comprobación integrada del API de Plazos para A → C no acredita la interfaz ni el recorrido conjunto de Salud (T8).
- Salud T3/T4 queda fuera: [ADR-036](../architecture/decisions/ADR-036-full-health-b10.md) exige orígenes aprobados y revisiones fijadas de plazos, coste, entregables y contrato, comprobación de ambos escritores de snapshots y del endpoint, y Gate 0 sintético. Comprobar cuatro dimensiones, nulos o datos caducados con explicación y acción, topes 59/39 y compuesta v0 intacta. T9/T10 no entran por defecto.
