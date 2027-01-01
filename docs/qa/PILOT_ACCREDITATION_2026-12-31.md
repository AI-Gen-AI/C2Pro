# Piloto: acreditación del despliegue del 31/12/2026

Registro puntual. El método para acreditar está en [Pilot CD: cadena de despliegue](./../runbooks/pilot-cd-chain.md); aquí queda solo qué se acreditó, cómo se contrastó y qué queda abierto.

## Qué se acreditó

| Pieza | Commit | Fuente |
|---|---|---|
| API, worker y scheduler | `67d29d10905fb9746367b278c99c2fd57247a1b1` | Declarado por G2 (la plataforma), servicios online |
| Web del alias del piloto | `6e32cf0d5684eae87ee59edd12fd03bf3f6f5d48` | Declarado por G2 (la plataforma de la web), deployment READY |

## Por qué los dos SHA son el mismo despliegue

`6e32cf0d` es la cabeza de la rama `preview/journey-v1-pilot`. Su padre `1a850eb31b` es el merge de `origin/integration/journey-v1` en esa rama, y su segundo padre es `67d29d10`, exactamente el mismo commit del API. Los dos commits que esa rama tiene por encima de integration (`216f56e5` y `6e32cf0d`) solo crean `apps/web/.pilot-deploy-marker`. Es decir: la web publicada es integration@`67d29d10` más un fichero marcador.

Consecuencia para quien acredite: el SHA de cabeza de la web **no está en `integration/journey-v1`** (la rama diverge: 31 commits por detrás, 3 propios). El commit integrado de la web se lee en el segundo padre del merge, no en la cabeza.

## Contraste independiente

El 01/01/2027 a las 04:56 CET el OpenAPI que servía el piloto era idéntico al de `67d29d10`: 166 rutas, 188 operaciones y los 398 esquemas sin diferencias. Coincide con lo declarado por G2. Salud en ese momento: `/api/v1/health/live`, `/api/v1/health/ready` (database up, redis up, breakers cerrados) y `/api/v1/health/worker` (colas `main` y `maintenance`) en 200.

## Límites

- Acredita el despliegue, no el funcionamiento completo del producto (así lo precisa G2). No sustituye la aceptación funcional.
- El commit del API lo declara la plataforma. El servicio aún no lo publica: desde #1570 `/health` devuelve `commit`, y a partir de un despliegue que lo incluya cualquiera puede leerlo sin acceso a Railway.
- El despliegue se hizo a mano: Pilot CD todavía no despliega, así que no queda registro del despliegue en GitHub.

## Deriva abierta el 01/01/2027

Cualquier despliegue anterior a los merges de esa mañana (#1570 versión en `/health`, #1574 CORS en los 500, #1572 permisos de stakeholders y #1552 partidas contratadas) sirve un contrato sin las cuatro operaciones de `contracted-parts` ni el campo `commit` de `/health`. Al acreditar, se compara el contrato servido con el del commit que se quiere acreditar.

## Producción

Los servicios de producción están apagados por decisión de G2: no se borran ni se levantan. Antes de retirarlos hay que identificar qué contienen sus volúmenes y de qué dependen, con copia si hay datos. Con los servicios apagados no hay cómputo.
