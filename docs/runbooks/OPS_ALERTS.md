# Runbook: alertas del piloto (errores, latencia y workers)

Qué avisa, cuándo avisa y qué hacer con cada aviso. Cubre la primera capa de
alertas del piloto: sin servicios nuevos de pago y sin guardar datos de nadie.

## Cómo llega el aviso

El vigilante (`.github/workflows/ops-alerts.yml`) corre cada 15 minutos y
publica el resultado en tres sitios:

1. **Una incidencia de GitHub** con la etiqueta `alerta-ops`. Es el canal que
   siempre existe: el repositorio ya avisa por correo a quien lo sigue cuando se
   abre una incidencia o falla una ejecución. Una sola incidencia abierta
   significa "el piloto está fuera de umbral"; solo se comenta cuando cambia el
   conjunto de alertas, y se cierra sola con la nota de recuperación.
2. **La ejecución en rojo** mientras haya alertas, con el informe en el resumen
   del paso.
3. **Un webhook**, si `PILOT_ALERT_WEBHOOK_URL` está configurado (el mismo
   secreto que ya usa Pilot CD para los fallos de despliegue). Recibe una línea
   JSON por ejecución con alertas; el campo `text` sirve tal cual en Slack.

No se avisa de nada que esté dentro de umbrales, y no se repite el mismo aviso
mientras la firma del conjunto de alertas no cambie.

## Qué se mide y con qué umbral

| Señal | De dónde sale | Umbral por defecto | Severidad |
| --- | --- | --- | --- |
| La API no responde | `GET /api/v1/health/live` (2 intentos) | sin respuesta o sin 200 | crítico |
| La API no está lista | `GET /api/v1/health/ready` | sin 200, o base de datos/Redis caídos | crítico |
| El worker no consume colas | `GET /api/v1/health/worker` | sin 200 o sin consumidores | crítico |
| El planificador no late | `GET /api/v1/health/scheduler` | sin latido o latido de más de 5 min | aviso |
| Errores 5xx | `GET /api/v1/health/telemetry` (ventana de 15 min) | ≥ 5 % con ≥ 20 peticiones | crítico |
| Latencia real | igual, percentil 95 | ≥ 3 000 ms con ≥ 20 peticiones | aviso |
| La API va lenta en el sondeo | latencia de `/health/live` y `/health/ready` | ≥ 5 000 ms | aviso |
| Sin telemetría | `GET /api/v1/health/telemetry` | token configurado y el endpoint no responde | aviso |

Los umbrales viven en `ops/watchdog/c2pro_watchdog.py` (`Thresholds`) y los
percentiles en `apps/api/src/core/observability/request_telemetry.py`. El
percentil se informa con el límite superior del tramo del histograma, así que
nunca queda por debajo de la latencia real.

Las rutas del informe son las **plantillas del framework**
(`/api/v1/projects/{project_id}/documents`), nunca la ruta que envió el cliente:
una petición a una dirección inventada cuenta como `(unmatched)`. El método pasa
por una lista cerrada (GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS, TRACE,
CONNECT) y cualquier otro se publica como `OTHER`. Así ningún texto libre (un
correo, un nombre de documento, un método inventado) puede acabar publicado en
una incidencia pública.

El tráfico que se mide es el del proceso que responde: la ventana es por
instancia, no agregada del servicio. Con una sola instancia en el piloto es
exactamente el tráfico del servicio; si algún día hay varias, el watchdog lee la
que atienda la petición.

## Qué hacer con cada alerta

**La API no responde.** Mira el servicio API en Railway (deployments y logs). Si
acaba de desplegarse, espera al arranque y comprueba `/api/v1/health/live` a
mano. Si no arranca, el log de arranque dice el motivo (variables que faltan,
migración, puerto).

**La API no está lista.** El detalle dice qué falla: `database=down` (Postgres
del piloto), `redis=down` (Redis del piloto) o un circuit breaker abierto hacia
un proveedor externo. Es un problema de dependencia, no de la aplicación.

**El worker no consume las colas.** Comprueba el servicio worker en Railway y
que consuma `document_ingestion`, `document_analysis` y `maintenance`. Sin
worker, las subidas se quedan en cola y el usuario ve "en proceso" para siempre.

**El planificador no late.** Beat sella una marca cada minuto en Redis y
`/health/scheduler` lee su antigüedad. Si el servicio scheduler se reinició hace
menos de cinco minutos, es esperado; si no, el servicio está parado y no corren
las tareas periódicas (reevaluación de plazos, retención de instantáneas,
reconciliadores de HITL). Si el endpoint responde `not_configured`, el piloto no
tiene caché configurada y esta señal no aplica. Si responde `unverifiable`, la
marca existe pero no se puede leer (clave corrupta): tampoco es un planificador
sano, se trata como fallo.

**Errores 5xx por encima del umbral.** El detalle trae las rutas que más fallan.
Con el `X-Request-ID` de una petición concreta, el log estructurado del API tiene
la traza. Mira también si coincide con un despliegue reciente.

**Latencia p95 por encima del umbral.** El detalle trae las rutas más lentas. Si
son de análisis de documentos, es esperado en documentos grandes: sube el umbral
solo si el tiempo es aceptable para el usuario, no para que la alerta calle.

**Sin telemetría.** El API responde pero no publica su ventana: o el despliegue
es anterior a esta funcionalidad, o `OPS_TELEMETRY_TOKEN` no coincide entre el
servicio y el secreto del repositorio. Sin ese dato no se vigila ni el 5xx ni la
latencia real.

## Qué falta de Jesús / G2 (una sola vez)

1. **Token de operaciones en el API del piloto.** En Railway, servicio del API
   del piloto → Variables → añadir `OPS_TELEMETRY_TOKEN` con un valor aleatorio
   largo (por ejemplo 32 bytes en hexadecimal). Sin él, `GET
   /api/v1/health/telemetry` responde 404 y no se expone nada.
2. **El mismo valor en GitHub.** Settings → Secrets and variables → Actions →
   secreto `OPS_TELEMETRY_TOKEN` con ese mismo valor.
3. **Confirmar `PILOT_API_URL`.** Es la variable de repositorio que ya usa Pilot
   CD; el vigilante la reutiliza. Si falta, la ejecución se para con un mensaje
   claro y no abre incidencia.
4. **Opcional, segundo canal:** secreto `PILOT_ALERT_WEBHOOK_URL` con un webhook
   de Slack/correo. Sin él, la incidencia de GitHub sigue siendo el canal.
5. **Desplegar el código** (lo hace Pilot CD cuando toque): hasta que el API
   nuevo esté desplegado, `/health/scheduler` y `/health/telemetry` no existen y
   el informe lo dirá como "sin telemetría".

Nada de esto requiere un plan de pago nuevo ni un servicio externo.

### Sentry (opcional, ya existe)

La web y el API ya tienen Sentry (`SENTRY_DSN`). Si el plan actual permite
reglas de alerta, una regla de "tasa de errores" sobre el proyecto del API
complementa al watchdog por dentro del proceso. No es requisito: el watchdog
cubre el 5xx y la latencia sin depender de Sentry. No se contrata nada para
esto.

Aviso: `ops/sentry/auth_alert_rules.yaml` y `ops/alert_routing.yml` son
declaraciones, no configuración viva. Ningún script ni workflow las aplica, así
que hoy no hay ninguna regla de Sentry activa por esa vía; crearlas es trabajo
aparte de esta PR.

## Cómo se ajusta

- Umbrales y reintentos: `Thresholds` en `ops/watchdog/c2pro_watchdog.py`.
- Frecuencia: el `cron` de `.github/workflows/ops-alerts.yml` (mínimo 5 minutos
  en GitHub; con 15 minutos el aviso llega con retraso acotado y sin ruido).
- Ventana de la telemetría: `DEFAULT_WINDOW_SECONDS` en
  `apps/api/src/core/observability/request_telemetry.py` (15 minutos).
- Silenciar una alerta concreta sin tocar código: comenta la incidencia y
  cierra; si el problema sigue, volverá a abrirse en el siguiente cambio de
  firma. Para silenciarla de verdad, ajusta su umbral en el PR correspondiente.

## Limitaciones conocidas

- El vigilante no puede avisar de su propia caída: si GitHub deja de ejecutar el
  cron, no hay incidencia. La ejecución programada deja rastro en la pestaña
  Actions; un silencio de más de una hora es en sí una señal.
- La ventana de tráfico es por proceso (ver arriba).
- La incidencia es pública, como el repositorio: por eso el informe solo lleva
  estados, recuentos y latencias, nunca datos de usuarios, proyectos o
  documentos.
