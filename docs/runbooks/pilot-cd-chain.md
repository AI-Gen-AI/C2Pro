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

Orden: gate → Railway (API primero, que aplica `alembic upgrade head` al arrancar; después worker y scheduler) → Vercel → smoke con `python3 .github/scripts/pilot_cd_smoke.py` (health, login de prueba y lectura del plan del proyecto sintético). Un fallo corta la cadena: lo posterior no se despliega y el run queda anotado; el job `alert` avisa por webhook si se ha configurado. En el workflow: `deploy-backend` (`.github/workflows/pilot-cd.yml:276`), `deploy-web` (`:432`), `smoke` (`:548`) y `alert` (`:574`).

Guardas antes de tocar nada, todas en `.github/workflows/pilot-cd.yml`:

- **Hosts de producción rechazados.** Si `PILOT_API_URL` o `PILOT_WEB_URL` apuntan a `c2pro.io`, `www.c2pro.io` o `c2pro-production.up.railway.app`, el gate falla (`:187-204`).
- **Nombres de proyecto de producción rechazados**, como segunda línea: `c2pro-api` (Railway) y `v0-c2-pro` (Vercel) (`:114-115`).
- **El token de Railway tiene que ser del proyecto del piloto**: se compara el proyecto del token con `PILOT_RAILWAY_PROJECT_ID` y si no coinciden el despliegue se corta (`:378`).
- **El proyecto web tiene que ser el allowlistado**, que está fijado en el propio workflow y no se lee de una variable, para que la guarda no se satisfaga con el mismo valor que comprueba (`:111`).
- **Solo commits integrados**: el commit pedido tiene que ser ancestro de `origin/integration/journey-v1` (`:237`).
- **CI verde del mismo commit**: espera hasta 60 minutos a que el check `CI Status` de ese SHA esté en verde (`:243-250`).

## Interruptor: PILOT_CD_ENABLED

Es una **variable de repositorio** (Settings → Secrets and variables → Actions → Variables), no un secreto. Solo el valor exacto `true` activa el despliegue; cualquier otro valor, o su ausencia, deja el workflow en verde **sin desplegar** (`.github/workflows/pilot-cd.yml:129-139`, la comparación es `!= "true"`).

Consecuencia práctica: **un run verde de Pilot CD no acredita ningún despliegue.** Hay que abrir el run y mirar los jobs:

| Job | Si desplegó | Si el interruptor está apagado |
|---|---|---|
| Gate | pasos "Require the pilot configuration" a "Wait for green CI" ejecutados | solo "Set up job" y "Check the pilot CD switch"; el resto `skipped` |
| Deploy Railway pilot | `success` | `skipped` |
| Deploy Vercel pilot web | `success` | `skipped` |
| Smoke the pilot | `success` | `skipped` |

El mensaje "Pilot CD is off" queda en el resumen del run (pestaña Summary), no en el log del paso.

## Cómo se acota el commit desplegado

Si el servicio no publica su commit, la acreditación depende de la plataforma. Antes de suponer que una ruta de versión existe, conviene saber que las rutas públicas del middleware de tenant son `/health`, `/api/v1/health`, `/docs`, `/redoc`, `/openapi.json`, `/api/v1/openapi.json`, `/`, `/api/v1/projects/health` y las de auth (`apps/api/src/core/middleware/tenant_isolation.py:140-155`); cualquier otra responde 401 del middleware exista o no la ruta, y **un 401 no prueba que el endpoint exista**. El comando de abajo usa `/api/v1/openapi.json`, que sí está en esa lista.

Desde #1570 (01/01/2027) el API publica el commit en `/health`: `curl -s <host>/api/v1/health` devuelve `{"status": "ok", "commit": "<sha>"}` tomado de `RAILWAY_GIT_COMMIT_SHA` (y de `GIT_COMMIT_SHA`, `SOURCE_VERSION` o `COMMIT_SHA` si la plataforma usa otro nombre), o `"unknown"` si el host no lo publica. Es una declaración de la plataforma sobre el build, no una prueba del artefacto. La comparación de contrato descrita más abajo solo acota el conjunto de commits candidatos: no identifica el commit en marcha. Acreditar el artefacto exige evidencia independiente del build o del despliegue (la propia plataforma o una comprobación fuera del proceso), no la comparación de contrato. En un despliegue anterior a #1570 el campo no aparece y `/health` responde solo `{"status": "ok"}`.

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

Es una cota por contrato, no una lectura del SHA: acota el conjunto de commits candidatos, no identifica el artefacto que está en marcha. Hay tres fuentes y no valen lo mismo:

- **El SHA declarado por el servicio.** Dice qué commit cree el host que sirve; vale lo que valga el host y no es prueba independiente del artefacto.
- **El contrato servido.** Acota candidatos por comparación de esquemas y rutas; no identifica el commit, porque varios commits pueden producir el mismo contrato.
- **La plataforma de despliegue.** Es la única de las tres que liga un artefacto concreto con un commit. Acreditar la identidad del código en marcha requiere esta, o una comprobación del artefacto fuera del proceso.

En la práctica, un campo de `/health` leído de una variable de la plataforma no cambia esa jerarquía: dice qué commit cree el host que sirve, y acreditar que el código en marcha es ese commit exige la plataforma o una comprobación del artefacto fuera del proceso.

Con acceso a la plataforma:

1. Railway → proyecto del piloto → cada servicio → Deployments: muestra el commit de cada deployment.
2. Logs del job `Deploy Railway pilot`: imprimen el SHA objetivo y el que confirma `wait_service` (`api: SUCCESS at <sha>`).
3. El smoke imprime `PILOT_CD_SHA`.

## Lo que falta para que la cadena sea acreditable

1. Desplegar un build que incluya #1570: a partir de ahí `/health` publica el commit con el que el servicio dice haber arrancado. Eso mejora la trazabilidad, pero **no sustituye a la plataforma**: sigue siendo una declaración del host y no acredita por sí sola que el artefacto en marcha sea ese commit. Mientras el despliegue sea anterior, `/health` responde sin el campo y solo cabe acotar por contrato.
2. Decidir si Pilot CD se activa. Mientras siga apagado, todo despliegue del piloto es manual y no queda en el registro de GitHub.
3. Confirmar con quien gestione la plataforma que existen los tres servicios de Railway. El workflow exige un servicio `scheduler` además del API y el worker (`PILOT_RAILWAY_SERVICE_SCHEDULER_ID`) y falla si el valor no identifica exactamente uno; que el worker consuma varias colas desde un mismo contenedor no sustituye a ese servicio.

## Secretos y variables

Configuración que el workflow exige antes de desplegar (Settings → Secrets and variables → Actions):

| Nombre | Tipo | ¿Obligatoria? | Uso |
|---|---|---|---|
| `RAILWAY_TOKEN` | secreto | sí | Token de proyecto de Railway del piloto (se envía como `Project-Access-Token`) |
| `VERCEL_TOKEN` | secreto | sí | Token con permiso de despliegue en el proyecto web del piloto |
| `PILOT_CLERK_SECRET_KEY` | secreto | sí | Instancia Clerk *development* del piloto (`sk_test_...`); el script rechaza una clave live |
| `PILOT_CD_ENABLED` | variable | sí, para desplegar | `true` activa; cualquier otro valor apaga |
| `PILOT_RAILWAY_PROJECT_ID` | variable | sí | Proyecto del piloto; el token tiene que ser de ese proyecto |
| `PILOT_RAILWAY_SERVICE_API_ID` | variable | sí | Servicio API: id completo, prefijo único o nombre exacto |
| `PILOT_RAILWAY_SERVICE_WORKER_ID` | variable | sí | Servicio worker |
| `PILOT_RAILWAY_SERVICE_SCHEDULER_ID` | variable | sí | Servicio scheduler |
| `PILOT_VERCEL_PROJECT_ID` | variable | sí | Tiene que ser el id de la allowlist del workflow |
| `PILOT_API_URL` | variable | sí | Base del API del piloto |
| `PILOT_WEB_URL` | variable | sí | Base de la web del piloto |
| `PILOT_CLERK_TEST_EMAIL` | variable | sí | Usuario del login de prueba |
| `PILOT_SMOKE_PROJECT_ID` | variable | sí | Proyecto sintético cuyo plan se lee en el smoke |
| `PILOT_VERCEL_BYPASS_SECRET` | secreto | no | Protection Bypass for Automation de la web del piloto |
| `PILOT_ALERT_WEBHOOK_URL` | secreto | no | Recibe un JSON por fallo |
| `PILOT_VERCEL_TEAM_ID` | variable | no | Solo si el proyecto web es de un equipo |
| `PILOT_CLERK_TEST_ORG_ID` | variable | no | Organización del tenant del piloto |

**Qué bloquea y qué no.** El gate comprueba doce valores: los tres secretos obligatorios y las nueve variables obligatorias de la tabla (`.github/workflows/pilot-cd.yml:152-185`). Si con el interruptor en `true` falta alguno de esos doce, el gate falla con la lista de lo que falta y no despliega. Las cuatro filas marcadas como no obligatorias **no** bloquean el despliegue; qué pasa si faltan:

| Falta | Consecuencia |
|---|---|
| `PILOT_VERCEL_BYPASS_SECRET` | El smoke de la web recibe 401/403 de Deployment Protection y falla con el mensaje que pide ese secreto (`.github/scripts/pilot_cd_smoke.py:141-155`). La cadena se corta en el smoke, no antes. |
| `PILOT_ALERT_WEBHOOK_URL` | No hay aviso por webhook; el run queda igualmente anotado (`.github/workflows/pilot-cd.yml:585`). |
| `PILOT_VERCEL_TEAM_ID` | El despliegue web va sin equipo, que es lo correcto para un proyecto personal (`.github/workflows/pilot-cd.yml:446`). |
| `PILOT_CLERK_TEST_ORG_ID` | El smoke exige que el usuario de prueba tenga una sola pertenencia (`.github/workflows/pilot-cd.yml:570`). |

## Activar y desactivar

Encender la cadena es una decisión de quien gobierna el proyecto; este runbook describe cómo funciona y no autoriza a activarla.

1. Configurar los doce valores obligatorios de la tabla anterior y, si se quieren, los cuatro opcionales.
2. Poner `PILOT_CD_ENABLED=true`.
3. Lanzar el workflow a mano (Actions → Pilot CD → Run workflow) y comprobar en el run que los tres jobs de despliegue se ejecutan y no se saltan. El mecanismo es manual: empujar a `integration/journey-v1` no dispara un despliegue del piloto.
4. Para apagar: cualquier otro valor, o borrar la variable. No requiere cambio de código.

Concurrencia: grupo `pilot-cd`, `cancel-in-progress: false`. Un despliegue en curso no se cancela al lanzar el siguiente; el nuevo espera turno.

Modo `BASIC` del workflow: no está acreditado como vía de despliegue del piloto; si se usa, se trata como una ejecución sin evidencia de identidad del artefacto.
