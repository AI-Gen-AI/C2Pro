# Piloto: cadena de despliegue (Pilot CD)

Complementa el [runbook operativo del piloto](./journey-v1-pilot.md) y el [runbook de CI/CD](./ci-cd-setup.md), que describen el camino de producción y no cubren esta cadena. Explica cómo funciona y cómo se comprueba; el estado concreto del piloto se consulta en el run de cada despliegue, no aquí.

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

## Cómo se acota el commit desplegado

Si el servicio no publica su commit, la acreditación depende de la plataforma. Antes de suponer que una ruta de versión existe, conviene saber que las rutas públicas del middleware de tenant son `/health`, `/docs`, `/redoc`, `/openapi.json`, `/` y las de auth; cualquier otra responde 401 del middleware exista o no la ruta, y **un 401 no prueba que el endpoint exista**.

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

El resultado útil de esa comparación son los esquemas que difieren: acotan en qué commits puede estar el despliegue, porque dos commits pueden compartir contrato y el que sirve el piloto estará entre los que producen ese contrato.

Es una cota por contrato, no una lectura del SHA. Para acreditar el SHA exacto hace falta, o la plataforma, o que el servicio lo publique.

Con acceso a la plataforma:

1. Railway → proyecto del piloto → cada servicio → Deployments: muestra el commit de cada deployment.
2. Logs del job `Deploy Railway pilot`: imprimen el SHA objetivo y el que confirma `wait_service` (`api: SUCCESS at <sha>`).
3. El smoke imprime `PILOT_CD_SHA`.

## Lo que falta para que la cadena sea acreditable

1. Publicar el commit en el servicio: una cabecera o un campo de build en `/health`. Sin eso, la acreditación depende de la plataforma.
2. Decidir si Pilot CD se activa. Mientras siga apagado, todo despliegue del piloto es manual y no queda en el registro de GitHub.
3. Confirmar con quien gestione la plataforma que existen los tres servicios de Railway. El workflow exige un servicio `scheduler` además del API y el worker (`PILOT_RAILWAY_SERVICE_SCHEDULER_ID`) y falla si el valor no identifica exactamente uno; que el worker consuma varias colas desde un mismo contenedor no sustituye a ese servicio.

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
