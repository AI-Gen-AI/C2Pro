# Piloto: cadena de despliegue (Pilot CD)

Estado verificado el 31/12/2026. Complementa el [runbook operativo del piloto](./journey-v1-pilot.md) y el [runbook de CI/CD](./ci-cd-setup.md), que describen el camino de producción y no cubren esta cadena.

## Qué despliega

`.github/workflows/pilot-cd.yml` despliega, desde un mismo commit de `integration/journey-v1`:

| Pieza | Destino |
|---|---|
| API | Railway, proyecto del piloto, servicio `api` |
| Worker Celery | Railway, proyecto del piloto, servicio `worker` |
| Scheduler | Railway, proyecto del piloto, servicio `scheduler` |
| Web | Vercel, proyecto del piloto (el único permitido) |

Orden: gate → Railway (API primero, que aplica `alembic upgrade head` al arrancar; después worker y scheduler) → Vercel → smoke con `python3 .github/scripts/pilot_cd_smoke.py` (health, login de prueba y lectura del plan del proyecto sintético). Un fallo corta la cadena: lo posterior no se despliega y el run queda anotado; el job `alert` avisa por webhook si se ha configurado.

El workflow no toca producción: rechaza por nombre los proyectos `c2pro-api` (Railway) y `v0-c2-pro` (Vercel), y exige que el token de Railway sea del proyecto allowlistado. También exige que el commit pedido esté en `integration/journey-v1` y espera hasta 60 minutos a que el check `CI Status` de ese mismo commit esté verde.

## Interruptor: PILOT_CD_ENABLED

Es una **variable de repositorio** (Settings → Secrets and variables → Actions → Variables), no un secreto. Solo el valor exacto `true` activa el despliegue; cualquier otro valor, o su ausencia, deja el workflow en verde **sin desplegar**.

Consecuencia práctica: **un run verde de Pilot CD no acredita ningún despliegue.** Hay que abrir el run y mirar los jobs:

| Job | Si desplegó | Si el interruptor está apagado |
|---|---|---|
| Gate | pasos "Require the pilot configuration" a "Wait for green CI" ejecutados | solo "Set up job" y "Check the pilot CD switch"; el resto `skipped` |
| Deploy Railway pilot | `success` | `skipped` |
| Deploy Vercel pilot web | `success` | `skipped` |
| Smoke the pilot | `success` | `skipped` |

El mensaje "Pilot CD is off" queda en el resumen del run (pestaña Summary), no en el log del paso.

## Estado verificado el 31/12/2026

- Los 6 runs de Pilot CD (del 30/12 22:26 UTC al 31/12 14:32 UTC) terminaron `success` con `Deploy Railway pilot`, `Deploy Vercel pilot web` y `Smoke the pilot` en `skipped`, y en el gate los pasos "Require the pilot configuration" a "Wait for green CI on this exact commit" también `skipped`. Conclusión: `PILOT_CD_ENABLED` no es `true` y **Pilot CD no ha desplegado nunca**.
- El piloto está vivo por otra vía: el despliegue manual con GO de L0 y ejecución de G2 que describe el [runbook operativo](./journey-v1-pilot.md). Fuera de GitHub no queda registro del commit desplegado.

## Cómo se acredita hoy el commit desplegado

La API del piloto **no publica su commit**: no hay endpoint de versión ni cabecera con el SHA, y `RAILWAY_GIT_COMMIT_SHA` no se expone en ninguna respuesta. Las rutas públicas del middleware de tenant son solo `/health`, `/docs`, `/redoc`, `/openapi.json`, `/` y las de auth; cualquier otra, incluida `/api/v1/version`, responde 401 del middleware exista o no la ruta. Un 401 no prueba que el endpoint exista.

Método disponible sin acceso a la plataforma: **comparar el OpenAPI que sirve el piloto con el del repo**.

```bash
curl -s https://<host-api-piloto>/api/v1/openapi.json -o /tmp/piloto.json
curl -s https://raw.githubusercontent.com/AI-Gen-AI/C2Pro/<commit>/docs/api/openapi.yaml -o /tmp/repo.yaml
python3 - <<'PY'
import json, yaml
p = json.load(open('/tmp/piloto.json'))
r = yaml.safe_load(open('/tmp/repo.yaml'))
ps, rs = p['components']['schemas'], r['components']['schemas']
print('rutas', len(p['paths']), len(r['paths']))
for n in sorted(set(ps) | set(rs)):
    if json.dumps(ps.get(n), sort_keys=True) != json.dumps(rs.get(n), sort_keys=True):
        print('difiere', n,
              sorted(((ps.get(n) or {}).get('properties') or {}).keys()), 'vs',
              sorted(((rs.get(n) or {}).get('properties') or {}).keys()))
PY
```

Resultado del 31/12/2026 contra el tip `c62b65e2`: 166 rutas y 188 operaciones idénticas; de 398 esquemas difieren 4, todos del mismo cambio (merge #1557, alertas C4 del plan de compras). Al piloto le faltan `milestone_alerts` en `ProcurementPlanView`, los esquemas `PlanMilestoneAlertView` y `MilestoneBand`, y `is_estimate` en `PurchaseDeadlineView`. Ese fichero del API no los tiene en `16dcca3e` (31/12 13:26 UTC) y sí en `8a8d5c5a` (31/12 14:32 UTC, merge de #1557). Por tanto el piloto sirve el contrato de `16dcca3e` **o de un commit anterior con el mismo contrato**, y está por detrás del tip.

Es una cota por contrato, no una lectura del SHA: dos commits pueden compartir contrato. Para acreditar el SHA exacto hace falta la plataforma.

Con acceso a la plataforma:

1. Railway → proyecto del piloto → cada servicio → Deployments: muestra el commit de cada deployment.
2. Logs del job `Deploy Railway pilot`: imprimen el SHA objetivo y el que confirma `wait_service` (`api: SUCCESS at <sha>`).
3. El smoke imprime `PILOT_CD_SHA`.

## Lo que falta para que la cadena sea acreditable

1. Publicar el commit en el servicio: una cabecera o un endpoint de build junto a `/health`. Es un cambio de código y hoy no existe; sin él la acreditación depende de la plataforma.
2. Decidir si Pilot CD se activa. Mientras siga apagado, todo despliegue del piloto es manual y no queda en el registro de GitHub.
3. Confirmar con G2 los tres servicios de Railway. Desde fuera, `/api/v1/health/worker` muestra dos colas (`main`, `maintenance`) en un mismo contenedor; el workflow exige además un servicio `scheduler` (`PILOT_RAILWAY_SERVICE_SCHEDULER_ID`) y falla si el valor no identifica exactamente uno.

## Secretos y variables

Configuración que el workflow exige antes de desplegar (Settings → Secrets and variables → Actions):

| Nombre | Tipo | Uso |
|---|---|---|
| `RAILWAY_TOKEN` | secreto | Token de proyecto de Railway del piloto (se envía como `Project-Access-Token`) |
| `VERCEL_TOKEN` | secreto | Token con permiso de despliegue en el proyecto web del piloto |
| `PILOT_CLERK_SECRET_KEY` | secreto | Instancia Clerk *development* del piloto (`sk_test_...`); el script rechaza una clave live |
| `PILOT_VERCEL_BYPASS_SECRET` | secreto, opcional | Protection Bypass for Automation; sin él el smoke recibe 401 en la web (SSO de Vercel) |
| `PILOT_ALERT_WEBHOOK_URL` | secreto, opcional | Recibe un JSON por fallo |
| `PILOT_CD_ENABLED` | variable | `true` activa; cualquier otro valor apaga |
| `PILOT_RAILWAY_PROJECT_ID` | variable | Proyecto del piloto; el token tiene que ser de ese proyecto |
| `PILOT_RAILWAY_SERVICE_API_ID` | variable | Servicio API: id completo, prefijo único o nombre exacto |
| `PILOT_RAILWAY_SERVICE_WORKER_ID` | variable | Servicio worker |
| `PILOT_RAILWAY_SERVICE_SCHEDULER_ID` | variable | Servicio scheduler |
| `PILOT_VERCEL_PROJECT_ID` | variable | Tiene que ser el id de la allowlist del workflow |
| `PILOT_VERCEL_TEAM_ID` | variable, opcional | Solo si el proyecto es de un equipo |
| `PILOT_API_URL` | variable | Base del API del piloto |
| `PILOT_WEB_URL` | variable | Base de la web del piloto |
| `PILOT_CLERK_TEST_EMAIL` | variable | Usuario del login de prueba |
| `PILOT_CLERK_TEST_ORG_ID` | variable, opcional | Organización del tenant del piloto; sin ella el smoke exige una sola pertenencia |
| `PILOT_SMOKE_PROJECT_ID` | variable | Proyecto sintético cuyo plan se lee en el smoke |

Con el interruptor en `true` y cualquier valor de la tabla vacío, el gate falla con la lista de lo que falta y no despliega.

## Activar y desactivar

1. Configurar secretos y variables de la tabla anterior.
2. Poner `PILOT_CD_ENABLED=true`.
3. Lanzar el workflow (Actions → Pilot CD → Run workflow) o empujar a `integration/journey-v1`, y comprobar en el run que los tres jobs de despliegue se ejecutan y no se saltan.
4. Para apagar: cualquier otro valor, o borrar la variable. No requiere cambio de código.

Concurrencia: grupo `pilot-cd`, `cancel-in-progress: false`. Un despliegue en curso no se cancela con el siguiente push; el nuevo espera turno.
