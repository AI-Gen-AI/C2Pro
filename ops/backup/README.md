# Copias de seguridad de la base del piloto (plan M-4)

Servicio programado que cada noche vuelca la base del piloto, cifra el volcado y
lo guarda en R2, con retención de 14 días, más un script de restauración probado
contra una base de usar y tirar.

Requisito de origen: plan de mejoras de Dirección del 30/12/2026, punto M-4.
Es obligatorio antes de subir los documentos reales de Abengoa al piloto.

**Hecho cuando:** aparece una copia en R2 y la restauración de prueba pasa. La
mitad que se puede comprobar sin acceso a Railway está en
[`evidence/2026-12-30-restore-drill.log`](./evidence/2026-12-30-restore-drill.log);
la otra mitad son los pasos del orquestador al final de este documento.

## Qué hay aquí

| Fichero | Para qué |
| --- | --- |
| `Dockerfile` | Imagen del servicio: `postgres:17-bookworm` (trae `pg_dump`, `pg_restore` y `psql`) más `age` y `awscli`. |
| `railway.json` | Definición del servicio programado: cron y política de reinicio. |
| `entrypoint.sh` | Arranque: una copia y salir (`RUN_MODE=once`) o bucle diario (`RUN_MODE=loop`). |
| `backup.sh` | Volcado, comprobación, cifrado, subida y retención. |
| `restore.sh` | Descarga, descifrado, guardarraíles y restauración con verificación. |
| `.env.example` | Lista de variables y cuáles son secretas. Sin valores reales. |
| `tests/restore-drill.sh` | Ensayo completo contra PostgreSQL desechable y un stub local de S3. |
| `tests/seed-drill.sql` | Esquema y datos sintéticos del ensayo (con RLS). |
| `tests/s3_stub.py` | Stub mínimo de S3 para el ensayo, sin salir de 127.0.0.1. |
| `evidence/` | Salida del ensayo ejecutado el 30/12/2026. |

## Definición del servicio en Railway

- **Raíz del servicio:** `ops/backup` (Railway lee `railway.json` y `Dockerfile` de ahí).
- **Periodicidad:** `cronSchedule: "0 2 * * *"` ([`railway.json:8`](./railway.json#L8)). Railway interpreta el cron en **UTC**: 02:00 UTC son las 03:00 en Madrid en horario de invierno y las 04:00 en verano. Si Dirección quiere las 03:00 locales todo el año, hay que mover el cron dos veces al año.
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
| `BACKUP_S3_ENDPOINT` | sí | no | `https://<account-id>.r2.cloudflarestorage.com`. |
| `BACKUP_S3_BUCKET` | sí | no | Bucket dedicado a copias, distinto del de documentos. |
| `BACKUP_S3_PREFIX` | no | no | Prefijo propio dentro del bucket. Por defecto `db-backups`. |
| `BACKUP_AWS_ACCESS_KEY_ID` | sí | sí | Token de API de R2 limitado a ese bucket (Object Read & Write). |
| `BACKUP_AWS_SECRET_ACCESS_KEY` | sí | sí | Igual. |
| `BACKUP_S3_REGION` | no | no | `auto` para R2. |
| `BACKUP_ENV` | no | no | Etiqueta del entorno en el nombre del objeto. Por defecto `piloto`. |
| `RETENTION_DAYS` | no | no | Días que se conservan. Por defecto y valor acordado: `14`. |

La clave **privada** de age no está en Railway ni en el repositorio: solo se usa
al restaurar, en la máquina desde la que se restaura.

## Qué hace una copia

1. Comprueba configuración y que el cliente de volcado no es más antiguo que el servidor (`pg_dump` se niega a volcar un servidor de versión mayor).
2. `pg_dump --format=custom` a un fichero temporal con permisos 0600 ([`backup.sh:125`](./backup.sh#L125)).
3. Comprueba que el volcado tiene índice (`pg_restore --list` no vacío) y tamaño mayor que cero ([`backup.sh:131`](./backup.sh#L131)). Si el volcado sale vacío o truncado, no se sube nada.
4. Cifra con `age` a la clave pública ([`backup.sh:137`](./backup.sh#L137)) y borra el volcado en claro.
5. Sube el objeto a R2 bajo el prefijo propio ([`backup.sh:156`](./backup.sh#L156)) y comprueba con `head-object` que el tamaño remoto coincide con el local ([`backup.sh:161`](./backup.sh#L161)).
6. Sube al lado un `.meta.json` con fecha, tamaño, sha256, número de entradas del índice y versión del servidor.
7. Purga del prefijo lo que supera `RETENTION_DAYS` ([`backup.sh:52`](./backup.sh#L52) y [`backup.sh:77`](./backup.sh#L77)).
8. Deja una única línea de resultado: `event=backup_ok ...` ([`backup.sh:171`](./backup.sh#L171)) o `event=backup_failed reason=...`.

Nombre del objeto:
`db-backups/piloto/c2pro-piloto-AAAAMMDDTHHMMSSZ.dump.age` (y su `.meta.json`).
La fecha va en el nombre y en el prefijo, así que la retención no depende del
reloj de R2 ni de metadatos: se puede comprobar listando el prefijo.

## Restauración

```bash
export BACKUP_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
export BACKUP_S3_BUCKET=c2pro-backups
export BACKUP_AWS_ACCESS_KEY_ID=...        # token de solo lectura basta
export BACKUP_AWS_SECRET_ACCESS_KEY=...

ops/backup/restore.sh \
  --key db-backups/piloto/c2pro-piloto-20261231T020000Z.dump.age \
  --target-url postgresql://postgres@127.0.0.1:5432/c2pro_restore \
  --identity-file /ruta/segura/age.key
```

Pasos: descarga el objeto, compara su sha256 con el del `.meta.json`
([`restore.sh:95`](./restore.sh#L95)), descifra con la clave privada
([`restore.sh:101`](./restore.sh#L101)), restaura en una sola transacción con
`--exit-on-error` ([`restore.sh:129`](./restore.sh#L129)) y verifica contando
tablas, filas, políticas RLS y la revisión de Alembic
([`restore.sh:148`](./restore.sh#L148)).

Guardarraíles, para que nadie restaure encima de la base buena por error:

- El nombre de la base destino tiene que contener `restore`, `scratch`, `drill`,
  `descartable`, `tirar` o `test`, salvo `--force` ([`restore.sh:114`](./restore.sh#L114)).
- La base destino tiene que estar vacía de tablas, salvo `--force` ([`restore.sh:122`](./restore.sh#L122)).
- Si el sha256 no coincide, no se restaura.
- `--no-owner` y `--clean` existen para casos concretos (clúster sin los roles
  originales, o rehacer una base de ensayo); no se usan por defecto.

## Ensayo local (evidencia)

```bash
PGBIN=/usr/lib/postgresql/17/bin ops/backup/tests/restore-drill.sh
```

El ensayo levanta un PostgreSQL desechable, siembra datos sintéticos con RLS,
arranca el stub de S3, ejecuta **`backup.sh` real**, comprueba la retención,
restaura con **`restore.sh` real** en una base nueva y compara con el origen.
También comprueba que los dos guardarraíles rechazan el destino que deben.

Resultado del 30/12/2026 (PostgreSQL 16.2, age 1.2.0, awscli 1.46.3):
`DRILL RESULT: PASS (checks=23)`
([`evidence/2026-12-30-restore-drill.log:55`](./evidence/2026-12-30-restore-drill.log#L55)).

Líneas que citan las dos mitades del criterio de aceptación:

- Copia subida y retención aplicada: `event=backup_ok ... bytes=6975 sha256=fdf781... toc_entries=18 pruned=2 retention_days=14` ([`evidence/2026-12-30-restore-drill.log:23`](./evidence/2026-12-30-restore-drill.log#L23)).
- Restauración verificada: `event=restore_ok ... tables=4 rows=10 policies=2 alembic=20260403_0003` ([`evidence/2026-12-30-restore-drill.log:38`](./evidence/2026-12-30-restore-drill.log#L38)), con origen y destino idénticos ([`evidence/2026-12-30-restore-drill.log:41`](./evidence/2026-12-30-restore-drill.log#L41)).

El ensayo cubre el ciclo completo salvo lo que exige R2 real y Railway real: la
subida a un bucket de Cloudflare y el disparo del cron. Eso son los pasos del
orquestador.

## Pasos que quedan para el orquestador

Nada de esto lo puede hacer Instinct: no tiene acceso a Railway ni a R2.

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

- **RPO 24 h** (una copia al día) y **RTO** estimado en minutos para una base del
  tamaño del piloto: el ensayo restaura en menos de un segundo un esquema de
  prueba; con el volumen real habrá que medirlo en el paso 7.
- **Una sola copia diaria y en un solo destino.** Si R2 se corrompe o el token
  se revoca, no hay segunda copia. Añadir un destino secundario es otra tarea.
- **No se verifica la restauración automáticamente cada noche.** El ensayo es
  manual y repetible; automatizarlo contra una base desechable sería el
  siguiente paso natural, pero gasta recursos del Postgres del piloto.
- **Cifrado en origen con age.** R2 no ve el contenido en claro y la clave
  privada nunca está en Railway. No se usa cifrado del lado del servidor de R2
  porque no añade nada sobre esto.
- **El volcado incluye dueños y privilegios** tal cual están en el origen. Para
  restaurar en un clúster sin esos roles hace falta `--no-owner`.
- **La base del piloto es Postgres de Railway.** Si el piloto pasa a Supabase
  gestionado, el script sigue valiendo cambiando solo `BACKUP_DATABASE_URL`.
