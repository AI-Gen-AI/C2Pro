# Copias de seguridad de la base del piloto (plan M-4)

Servicio programado que cada noche vuelca la base del piloto, cifra el volcado y
lo guarda en R2, con retención de 14 días, más un script de restauración probado
contra una base de usar y tirar.

Requisito de origen: plan de mejoras de Dirección del 30/12/2026, punto M-4.
Es obligatorio antes de subir documentos reales al piloto.

**Hecho cuando:** aparece una copia en R2 y la restauración de prueba pasa. La
mitad que se puede comprobar sin acceso a Railway está en
[`evidence/2026-12-30-restore-drill.log`](./evidence/2026-12-30-restore-drill.log);
la otra mitad son los pasos del orquestador al final de este documento.

## Qué hay aquí

| Fichero | Para qué |
| --- | --- |
| `Dockerfile` | Imagen del servicio: `postgres:18-bookworm` (trae `pg_dump`, `pg_restore` y `psql` de la misma versión que el piloto) más `age` y `awscli`. |
| `railway.json` | Definición del servicio programado: cron y política de reinicio. |
| `entrypoint.sh` | Arranque: una copia y salir (`RUN_MODE=once`) o bucle diario (`RUN_MODE=loop`). |
| `backup.sh` | Volcado, comprobación, cifrado, subida y retención. |
| `restore.sh` | Descarga, descifrado, guardarraíles y restauración con verificación. |
| `.env.example` | Lista de variables y cuáles son secretas. Sin valores reales. |
| `tests/restore-drill.sh` | Ensayo completo contra PostgreSQL desechable y un stub local de S3. |
| `tests/restore-scale-drill.sh` | El mismo ciclo con una base del tamaño de un piloto, para medir tiempos. |
| `tests/seed-drill.sql` | Esquema y datos sintéticos del ensayo (con RLS). |
| `tests/s3_stub.py` | Stub mínimo de S3 para el ensayo, sin salir de 127.0.0.1. |
| `evidence/` | Salida del ensayo ejecutado el 30/12/2026. |

## Definición del servicio en Railway

- **Raíz del servicio:** `ops/backup` (Railway lee `railway.json` y `Dockerfile` de ahí).
- **Periodicidad:** `cronSchedule: "0 2 * * *"` ([`railway.json`](./railway.json)). Railway interpreta el cron en **UTC**: 02:00 UTC son las 03:00 en Madrid en horario de invierno y las 04:00 en verano. Si Dirección quiere las 03:00 locales todo el año, hay que mover el cron dos veces al año.
- **Ejecución:** un contenedor efímero por disparo. Arranca, hace la copia, termina. No hay demonio de cron dentro del contenedor: el planificador es el de Railway, que es el único reloj fiable que tenemos en esa plataforma.
- **Reinicios:** `restartPolicyType: NEVER`. Si la copia falla, no se reintenta sola: queda el fallo en los logs y la ejecución de la noche siguiente.
- **Sin healthcheck:** el contenedor termina al acabar; un healthcheck lo marcaría como caído.
- **Alternativa sin planificador:** `RUN_MODE=loop` mantiene el contenedor encendido y repite la copia cada `LOOP_INTERVAL_SECONDS` (86400 por defecto). No es lo recomendado: cuesta un servicio siempre encendido.

## Variables y secretos

Ningún secreto va en el repositorio. Se pegan en Variables del servicio en
Railway; la lista completa está en [`.env.example`](./.env.example).

| Variable | Obligatoria | Secreta | Origen |
| --- | --- | --- | --- |
| `BACKUP_DATABASE_URL` | sí | sí | Cadena de conexión del Postgres del piloto (referencia `${{Postgres.DATABASE_URL}}` dentro del proyecto de Railway). |
| `AGE_PUBLIC_KEY` | sí | no | Clave pública `age1...` de la pareja que custodia Presidencia. |
| `BACKUP_S3_ENDPOINT` | sí | no | `https://<account-id>.r2.cloudflarestorage.com`. Si el bucket está acogido a la jurisdicción UE de R2, el endpoint lleva el segmento `eu`: `https://<account-id>.eu.r2.cloudflarestorage.com`. |
| `BACKUP_S3_BUCKET` | sí | no | Bucket dedicado a copias, distinto del de documentos. |
| `BACKUP_S3_PREFIX` | no | no | Prefijo propio dentro del bucket. Por defecto `db-backups`. |
| `BACKUP_AWS_ACCESS_KEY_ID` | sí | sí | Token de API de R2 limitado a ese bucket (Object Read & Write). |
| `BACKUP_AWS_SECRET_ACCESS_KEY` | sí | sí | Igual. |
| `BACKUP_S3_REGION` | no | no | `auto` para R2, también con el endpoint de jurisdicción UE: R2 no usa regiones SigV4 reales. |
| `BACKUP_ENV` | no | no | Etiqueta del entorno en el nombre del objeto. Por defecto `piloto`. |
| `RETENTION_DAYS` | no | no | Días que se conservan. Por defecto y valor acordado: `14`. Mínimo `1`: con `0` no habría copias. |

Un bucket acogido a la **jurisdicción UE** de R2 garantiza la residencia de los
datos en la Unión Europea y obliga a usar el endpoint con el segmento `eu`. La
región de firma sigue siendo `auto`. Un bucket solo con ubicación europea
(`WEUR`) coloca los datos en Europa Occidental, pero es una colocación *best
effort* y no una garantía de residencia; para un argumento de DPA hay que usar la
jurisdicción. Fuente: <https://developers.cloudflare.com/r2/reference/data-location/>.

La clave **privada** de age no está en Railway ni en el repositorio: solo se usa
al restaurar, en la máquina desde la que se restaura.

## Qué hace una copia

1. Comprueba configuración y que el cliente de volcado no es más antiguo que el servidor (`pg_dump` se niega a volcar un servidor de versión mayor).
2. `pg_dump --format=custom` a un fichero temporal con permisos 0600 ([`backup.sh`](./backup.sh)).
3. Comprueba que el volcado tiene índice (`pg_restore --list` no vacío) y tamaño mayor que cero ([`backup.sh`](./backup.sh)). Si el volcado sale vacío o truncado, no se sube nada.
4. Cifra con `age` a la clave pública ([`backup.sh`](./backup.sh)) y borra el volcado en claro.
5. Sube el objeto a R2 bajo el prefijo propio ([`backup.sh`](./backup.sh)) y comprueba con `head-object` que el tamaño remoto coincide con el local ([`backup.sh`](./backup.sh)).
6. Sube al lado un `.meta.json` con fecha, tamaño, sha256, número de entradas del índice y versión del servidor.
7. Purga del prefijo lo que supera `RETENTION_DAYS` ([`backup.sh`](./backup.sh)). Si el
   listado del prefijo falla, la copia se da por fallida; si el borrado devuelve
   objetos con error, también.
8. Deja una única línea de resultado: `event=backup_ok ...` ([`backup.sh`](./backup.sh)) o `event=backup_failed reason=...`.

Nombre del objeto:
`db-backups/piloto/c2pro-piloto-AAAAMMDDTHHMMSSZ.dump.age` (y su `.meta.json`).
La fecha va en el nombre y en el prefijo, así que la retención no depende del
reloj de R2 ni de metadatos: se puede comprobar listando el prefijo.

## Restauración

```bash
export BACKUP_S3_ENDPOINT=https://<account-id>.eu.r2.cloudflarestorage.com
export BACKUP_S3_BUCKET=c2pro-piloto-backups
export BACKUP_AWS_ACCESS_KEY_ID=...        # token de solo lectura basta
export BACKUP_AWS_SECRET_ACCESS_KEY=...

ops/backup/restore.sh \
  --key db-backups/piloto/c2pro-piloto-20261231T020000Z.dump.age \
  --target-url postgresql://postgres@127.0.0.1:5432/c2pro_restore \
  --identity-file /ruta/segura/age.key
```

Pasos: comprueba el destino, descarga el objeto, compara su sha256 con el del
`.meta.json`, descifra con la clave privada, restaura en una sola transacción con
`--exit-on-error` y verifica contando tablas, filas, políticas RLS y la revisión
de Alembic. El log deja el tiempo de cada fase en milisegundos y un campo
`verified=yes|no`.

Guardarraíles, para que nadie restaure encima de la base buena por error:

- **Sin huella no se restaura.** Si falta el sha256, no tiene formato o el
  `.meta.json` no se puede bajar, `restore.sh` para antes de descifrar. Para el
  caso excepcional de restaurar un fichero que no se puede verificar existe
  `--allow-unverified`, que lo permite y deja `restore_unverified reason=...` en
  el log y `verified=no` en la línea de resultado.
- **Una huella que no coincide no se salta nunca**, con flag ni sin él: o el
  fichero está corrupto o no es el que dice el metadato. Para eso no hay
  excepción, y por eso `--allow-unverified` solo cubre la huella ausente o mal
  formada.
- El nombre de la base sale de la ruta de la URL, y se rechaza cualquier URL con
  `dbname=` u `options=` en la query, porque cambian el destino real. Además se
  comprueba contra el servidor: `select current_database()` tiene que coincidir
  con el nombre validado.
- El nombre de la base destino tiene que contener `restore`, `scratch`, `drill`,
  `descartable`, `tirar` o `test`, salvo `--force`.
- La base destino tiene que estar vacía de tablas, salvo `--force`.
- `--no-owner` y `--clean` existen para casos concretos (clúster sin los roles
  originales, o rehacer una base de ensayo); no se usan por defecto.
- **El destino necesita las extensiones que usa el origen.** El volcado crea
  `vector` (pgvector) y `pg_stat_statements`, y `pg_restore` va con
  `--exit-on-error`: sin esos módulos la restauración se para. La imagen del
  servicio de copias es `postgres:18-bookworm`, que **no** trae pgvector; para
  restaurar hace falta una imagen que sí lo traiga
  (`pgvector/pgvector:0.8.7-pg18-bookworm`) o instalar la extensión en el
  destino.
- **Los roles del origen no viajan en el volcado.** Lleva dueños y ACL, pero no
  crea roles: en la copia del piloto el que falta en un clúster nuevo es
  `c2pro_admin_ops`, y sin él `pg_restore` se para con
  `role "c2pro_admin_ops" does not exist` aunque la restauración vaya en una sola
  transacción. Dos salidas: `--no-owner` (que en `restore.sh` implica también
  `--no-privileges`, y por tanto pierde dueños y privilegios) o crear los roles
  sin acceso y repetir.

## Qué no cubre esta copia: los documentos

El volcado es de la base. Los ficheros de los documentos viven en el bucket R2
`c2pro-documents` (`apps/api/src/config.py:253-259`), que no entra en la copia.
Sin esos objetos, una restauración deja la base con documentos cuyos bytes no
existen: cualquier lectura, reproceso o descarga falla, y el fallo aparece
tarde, cuando alguien abre el documento.

Qué hay en ese bucket, y qué condiciones hay que cumplir para copiarlo sin parar
la aplicación:

- Cada revisión vive en una clave inmutable direccionada por el SHA-256 de su
  contenido (`apps/api/src/documents/domain/storage_keys.py:1-13`):
  `tenants/{tenant}/projects/{project}/documents/{document}/revisions/{sha256}{ext}`.
  Una revisión nueva no sobrescribe, mueve ni borra la anterior; los documentos
  anteriores a las revisiones conservan su clave heredada `{id}{ext}`.
- La copia incremental **no** se decide comparando los ficheros: `age` produce
  bytes distintos cada vez que cifra el mismo original. Se decide por el
  manifiesto: qué huella del original ya está copiada y cuál no.

Que la clave lleve la huella no basta para copiar sin parar la aplicación. Para
eso hacen falta estas condiciones:

- Copiar los objetos **después** de cerrar el volcado, para que todo lo que ese
  volcado referencia ya esté subido cuando se copie.
- No dar la copia por buena hasta encontrar en el destino **todos** los objetos
  que el volcado referencia. En destino se comprueban la presencia, el tamaño y
  el SHA-256 del fichero **cifrado**; el SHA-256 del **original** se comprueba al
  leerlo, antes de cifrar, y otra vez al restaurar, después de descifrar. Si falta
  uno, la copia falla y se avisa; no se da por hecha a medias.
- Tratar aparte las claves heredadas `{id}{ext}` y los borrados ocurridos entre el
  volcado y la copia: si falta un objeto o su huella no coincide, la copia falla y
  se avisa. Que la clave heredada se pueda sobrescribir no lo impide el nombre,
  pero la aplicación ya no escribe en esas claves (ver más abajo), así que a
  efectos de la copia son objetos que sólo hay que leer.

**R2 no ofrece versionado de bucket.** La tabla de compatibilidad de la API S3 de
Cloudflare marca `PutBucketVersioning` y `GetBucketVersioning` como no
implementadas, y las notas de versión no lo anuncian (consultado el 2 de enero de
2027: <https://developers.cloudflare.com/r2/api/s3/api/> y
<https://developers.cloudflare.com/r2/platform/release-notes/>). Cualquier diseño
que se apoye en versiones o en un `versionId` no se puede ejecutar en R2: no se
puede activar, no hay `versionId` que anotar y no protege de un borrado ni de una
sobrescritura.

Requisitos de la solución futura. No está hecha: el diseño vive en su propio
issue (#1619) y nada de esto se considera operativo sin evidencia de recuperación
y una estimación de coste aprobada.

1. **El manifiesto guarda dos huellas por objeto**: la del original, calculada
   al leerlo y **antes** de cifrarlo, y la del fichero cifrado que se sube, con
   su tamaño. La lista de objetos es la **unión, sin repetidos**, de todos los
   `document_revisions.blob_key` y de los `documents.storage_url` del volcado:
   `storage_url` solo apunta a la revisión vigente (`storage_keys.py:10-11`,
   «never read as history»), y las anteriores solo están en
   `document_revisions`. Cada una de esas claves queda asociada a su entrada; si
   falta una sola, la copia falla y se avisa.
2. **Cada objeto se cifra antes de subirlo**, con la clave privada fuera de
   Cloudflare y de Railway (`age` por objeto). Las dos opciones no son
   equivalentes: con cifrado del lado del servidor la clave la tiene Cloudflare y
   puede leer el contenido, que es justo lo que se quiere evitar. Qué protege y
   qué no: esto protege **la copia**; los originales de `c2pro-documents` no
   llevan ese cifrado, así que el original sigue dependiendo del control de
   acceso del bucket y de sus credenciales.
3. **Qué se comprueba y dónde.** En el destino está el objeto cifrado, así que su
   huella no es la del documento. Al copiar se comprueba que el objeto cifrado
   llegó entero (presencia, tamaño y SHA-256 del cifrado) y que la huella del
   original coincide con la esperada. La prueba completa es al restaurar: se
   descifra y se comprueba la huella del original. Por eso el ensayo de
   recuperación es obligatorio y no un extra.

   **De dónde sale la huella esperada**, siempre leída del mismo volcado y en
   este orden:

   - si hay fila en `document_revisions` con esa `blob_key`, su `blob_hash`
     (`reupload_document_use_case.py:88-113` crea esa fila con la clave
     heredada);
   - si no la hay y `storage_url` es la clave heredada, `documents.file_hash`;
   - si `file_hash` es nulo (la columna llegó en `20260406_0001`), **no hay
     huella previa**: se anota la observada al copiar y se marca «sin huella
     previa». Eso acredita que la copia no cambia desde entonces, no que el
     original fuera el que se subió. Esos casos se cuentan y se declaran aparte;
     no pasan por verificados.

   «Calculada al copiar» no sirve como huella esperada: se compararía consigo
   misma.
4. El token que lee `c2pro-documents` es distinto del de `backup.sh`, que está
   limitado al bucket de copias.

Las claves nuevas ya llevan el SHA-256 del contenido en el nombre, así que ese
diseño puede partir de clave y huella, sin versiones. Las claves heredadas
`{id}{ext}` necesitan el tratamiento aparte del punto 3: la aplicación ya no
escribe en ellas (`storage_keys.py:13-14`; `upload_file` no tiene llamadas en
`apps/api/src`), así que no se sobrescriben aunque el nombre lo permitiría.


## Ensayo local (evidencia)

```bash
PGBIN=/usr/lib/postgresql/18/bin ops/backup/tests/restore-drill.sh
PGBIN=/usr/lib/postgresql/18/bin ops/backup/tests/restore-scale-drill.sh
```

El ensayo levanta un PostgreSQL desechable, siembra datos sintéticos con RLS,
arranca el stub de S3, ejecuta **`backup.sh` real**, comprueba la retención,
restaura con **`restore.sh` real** en una base nueva y compara con el origen.
Comprueba los guardarraíles del destino (nombre no descartable, base con tablas,
`dbname=` en la URL), la integridad del artefacto (sin huella, huella que no
coincide, metadatos ausentes, objeto truncado) y que `--allow-unverified`
restaura dejando rastro, y que un desajuste de huella no se salta ni con ese
flag. Son 43 comprobaciones. El mismo ensayo corre en CI en
la imagen `postgres:18` (`.github/workflows/backup-restore-drill.yml`).

Resultados del 31/12/2026, todo en local (PostgreSQL 18.7, age 1.2.1, awscli
1.46.3, 2 vCPU, 1 GB de RAM):

| Ensayo | Base | Volcado | Copia completa | Restauración completa | Resultado |
| --- | --- | --- | --- | --- | --- |
| esquema pequeño | 4 tablas, 10 filas | 7 KB | 3,7 s | 0,7 s | PASS (43 comprobaciones) |
| a escala | 222 MB, 1.004 documentos | 117 MB | 12,7 s | 7,0 s | PASS (14 comprobaciones) |

Fases medidas en el ensayo a escala: `pg_dump` 6,9 s · cifrado con age 0,12 s ·
subida 4,9 s · retención 0,35 s · guardarraíles 0,02 s · descarga 1,5 s ·
descifrado 0,19 s · `pg_restore` 4,9 s · verificación 0,06 s. El volcado sale a
17,1 MB/s y la restauración a 23,8 MB/s, con un núcleo cada una. La subida a un
stub local no dice nada del ancho de banda de R2: en el piloto habrá que
volver a medirla.

Evidencias: [`evidence/2026-12-31-restore-drill.log`](./evidence/2026-12-31-restore-drill.log)
y [`evidence/2026-12-31-restore-scale-drill.log`](./evidence/2026-12-31-restore-scale-drill.log).
La del 30/12 queda como histórico
([`evidence/2026-12-30-restore-drill.log`](./evidence/2026-12-30-restore-drill.log)).

Líneas que citan las dos mitades del criterio de aceptación (ensayo a escala):

- Copia subida: `event=backup_ok ... bytes=116964850 ... dump_ms=6853 encrypt_ms=121 upload_ms=4943 prune_ms=345 total_ms=12640`.
- Restauración verificada: `event=restore_ok ... tables=4 rows=2032 policies=2 alembic=20260403_0003 verified=yes ... restore_ms=4906 total_ms=7000`, con origen y destino idénticos en huella de contenido (`1004;204800258;...`).

## Pasos que quedan para el orquestador

Nada de esto lo puede hacer Instinct: no tiene acceso a Railway ni a R2.

### Qué hay que pedir, en concreto

| Qué | Valor o forma exacta | Para qué variable |
| --- | --- | --- |
| Bucket de R2 dedicado a copias | Nombre propuesto: `c2pro-piloto-backups`. Distinto del de documentos. | `BACKUP_S3_BUCKET` |
| Token de API de R2 | Permiso **Object Read & Write**, limitado a ese bucket. Devuelve dos valores: Access Key ID y Secret Access Key. | `BACKUP_AWS_ACCESS_KEY_ID` y `BACKUP_AWS_SECRET_ACCESS_KEY` |
| Endpoint de la cuenta R2 | `https://<account-id>.r2.cloudflarestorage.com` (el *account id* de Cloudflare, no el nombre del bucket). Con jurisdicción UE: `https://<account-id>.eu.r2.cloudflarestorage.com`. | `BACKUP_S3_ENDPOINT` |
| Pareja de claves age | Pública (`age1...`) al servicio; privada a custodia de Dirección, fuera de Railway y fuera del repositorio. | `AGE_PUBLIC_KEY` |
| Cadena de conexión del Postgres del piloto | Referencia `${{Postgres.DATABASE_URL}}` dentro del proyecto de Railway. | `BACKUP_DATABASE_URL` |
| Capacidad del bucket | Ver cálculo abajo. Propuesta: 25 GB con aviso al 80 %. | — |

Cálculo de capacidad, con lo medido: un volcado cifrado ocupa aproximadamente lo
que el volcado comprimido de la base. En el ensayo, una base de 223 MB dio un
volcado de 117 MB, o sea un 52 %. Con retención de 14 días son 14 copias: si la
base del piloto crece hasta 1 GB, el bucket necesita unos 8 GB. 25 GB deja
margen para el doble de tamaño y para las copias manuales de antes de una
migración. R2 cobra por almacenamiento, no por descarga, así que una restauración
no cuesta nada en tráfico.

Espacio temporal en el contenedor: `pg_dump` y el cifrado necesitan a la vez el
volcado en claro y el cifrado, o sea unos 2,2 veces el tamaño del volcado
(≈ 260 MB por 117 MB de volcado). El disco efímero de Railway lo cubre de sobra
para el tamaño del piloto.

1. **Bucket y token en R2.** Crear un bucket dedicado a copias (distinto del de
   documentos) y un token de API con permiso Object Read & Write solo sobre ese
   bucket. Guardar `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET` y las dos claves.
2. **Pareja de claves age.** Generar en un equipo de confianza:
   `age-keygen -o age.key`. La privada se custodia fuera de Railway (Presidencia)
   y no se versiona. La pública (`age-keygen -y age.key`) es la que va a Railway.
3. **Servicio en Railway.** Nuevo servicio vacío en el proyecto del piloto,
   origen este repositorio, *root directory* `ops/backup`. Railway detecta el
   `Dockerfile` y el `railway.json` (cron 02:00 UTC, sin reinicio automático).
4. **Variables y secretos.** Cargar la tabla de arriba. `BACKUP_DATABASE_URL`
   como referencia al servicio Postgres del proyecto; las claves de R2 y la
   cadena de conexión, como secretos.
5. **Primera ejecución.** Lanzar el servicio a mano ("Run now" / *Deploy*) y
   mirar el log: tiene que salir `event=backup_ok` con `key=`, `bytes=` y
   `sha256=`. Si sale `event=backup_failed`, el motivo va en la propia línea.
6. **Comprobar la copia en R2.** Verificar que el objeto
   `db-backups/piloto/c2pro-piloto-<fecha>.dump.age` y su `.meta.json` existen, y
   que el tamaño coincide con el del log.
7. **Restauración de prueba contra base aislada.** Crear una base desechable en
   el Postgres del piloto (o en otro clúster), descargar el objeto y ejecutar
   `restore.sh` con la clave privada. Pegar en la PR la línea `event=restore_ok`.
   Ojo: esa base desechable consume disco del mismo Postgres; borrarla al acabar.
8. **Avisar a Dirección** de que M-4 queda cerrado, con la fecha de la primera
   copia y el resultado de la restauración.

Con eso se cumple el "hecho cuando". Mientras no esté, sigue vigente la regla del
runbook del piloto: sin copia cifrada verificable, prohibido subir documentos
privados.

## Límites y decisiones (provisionales hasta que Dirección diga otra cosa)

- **RPO 24 h** (una copia al día) y **RTO medido**: 7,2 s para una base de
  223 MB en local, de los cuales 4,8 s son `pg_restore` (ensayo a escala del
  31/12/2026). Extrapolando linealmente, una base de 1 GB tardaría alrededor de
  medio minuto; a eso hay que sumar la descarga desde R2, que en local no se
  puede medir. El RTO real se confirma en el paso 7, contra el Postgres del
  piloto.
- **Una sola copia diaria y en un solo destino.** Si R2 se corrompe o el token
  se revoca, no hay segunda copia. Añadir un destino secundario es otra tarea.
- **No se verifica la restauración automáticamente cada noche.** El ensayo es
  manual y repetible; automatizarlo contra una base desechable sería el
  siguiente paso natural, pero gasta recursos del Postgres del piloto.
- **Cifrado en origen con age.** R2 no ve el contenido en claro y la clave
  privada nunca está en Railway. No se usa cifrado del lado del servidor de R2
  porque no añade nada sobre esto.
- **El volcado incluye dueños y privilegios** tal cual están en el origen, pero
  no los roles. En un clúster sin ellos hay dos caminos: `--no-owner` (que
  implica `--no-privileges`) o crear los roles vacíos y repetir la restauración.
- **La copia es solo de la base.** Los ficheros de los documentos viven en el
  bucket R2 `c2pro-documents` y no entran en el volcado: ver «Qué no cubre esta
  copia».
- **La base del piloto es Postgres de Railway.** Si el piloto pasa a Supabase
  gestionado, el script sigue valiendo cambiando solo `BACKUP_DATABASE_URL`.
