#!/usr/bin/env bash
# Ensayo de restauración de las copias de seguridad (plan M-4) contra una base
# local de usar y tirar.
#
# Levanta un PostgreSQL desechable, siembra datos sintéticos con RLS, ejecuta
# backup.sh real contra un stub local de S3, comprueba la retención, restaura la
# copia en una base nueva con restore.sh real y compara el resultado con el
# origen. Además comprueba que restore.sh rechaza destinos no descartables.
#
# Requiere: binarios de PostgreSQL (initdb, pg_ctl, psql, createdb, pg_dump,
# pg_restore), age, age-keygen, aws (awscli) y python3.
#
#   PGBIN=/usr/lib/postgresql/17/bin ops/backup/tests/restore-drill.sh
#
# KEEP_WORK=1 conserva el directorio de trabajo para inspeccionarlo.
set -Eeuo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ops_dir="$(cd "${here}/.." && pwd)"

PGBIN="${PGBIN:-$(pg_config --bindir 2>/dev/null || true)}"
[[ -n "${PGBIN}" && -x "${PGBIN}/initdb" ]] \
  || { printf 'Falta PGBIN con initdb/pg_ctl (por ejemplo PGBIN=/usr/lib/postgresql/17/bin)\n'; exit 2; }
export PATH="${PGBIN}:${PATH}"

for tool in initdb pg_ctl psql createdb pg_dump pg_restore age age-keygen aws python3; do
  command -v "${tool}" >/dev/null || { printf 'Falta la herramienta: %s\n' "${tool}"; exit 2; }
done

WORK="$(mktemp -d /tmp/c2pro-backup-drill.XXXXXX)"
PGPORT="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')"
S3PORT="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')"
S3_PID=""
PG_STARTED=0

pass=0
fail=0

check() { # nombre resultado(0=ok)
  if [[ "$2" == "0" ]]; then
    printf 'CHECK %-52s PASS\n' "$1"
    pass=$(( pass + 1 ))
  else
    printf 'CHECK %-52s FAIL\n' "$1"
    fail=$(( fail + 1 ))
  fi
}

cleanup() {
  if [[ -n "${S3_PID}" ]]; then kill "${S3_PID}" 2>/dev/null || true; fi
  if (( PG_STARTED == 1 )); then
    pg_ctl -D "${WORK}/pgdata" -m immediate -w stop >/dev/null 2>&1 || true
  fi
  if [[ "${KEEP_WORK:-0}" == "1" ]]; then
    printf 'drill_workdir=%s\n' "${WORK}"
  else
    rm -rf "${WORK}"
  fi
}
trap cleanup EXIT

count_tables() { psql "$1" -X -A -t -c "select count(*) from pg_tables where schemaname='public'"; }
count_policies() { psql "$1" -X -A -t -c "select count(*) from pg_policies"; }
alembic_of() { psql "$1" -X -A -t -c "select version_num from alembic_version" 2>/dev/null || echo "n/a"; }
count_rows() {
  local url="$1" total=0 table n
  while read -r table; do
    [[ -n "${table}" ]] || continue
    n=$(psql "${url}" -X -A -t -c "select count(*) from \"${table}\"")
    total=$(( total + n ))
  done < <(psql "${url}" -X -A -t -c "select tablename from pg_tables where schemaname='public' order by 1")
  printf '%s' "${total}"
}

# ---------------------------------------------------------------------------
# 1. PostgreSQL desechable
# ---------------------------------------------------------------------------
printf 'drill_step=1_initdb\n'
initdb -D "${WORK}/pgdata" -U postgres --auth=trust >"${WORK}/initdb.log" 2>&1
pg_ctl -D "${WORK}/pgdata" -l "${WORK}/postgres.log" -w -o \
  "-p ${PGPORT} -k ${WORK} -c listen_addresses=127.0.0.1 -c fsync=off -c full_page_writes=off" \
  start >/dev/null
PG_STARTED=1
export PGHOST=127.0.0.1 PGPORT="${PGPORT}" PGUSER=postgres PGDATABASE=postgres

createdb c2pro_drill
psql -d c2pro_drill -X -v ON_ERROR_STOP=1 -q -f "${here}/seed-drill.sql"
source_tables=$(count_tables c2pro_drill)
source_rows=$(count_rows c2pro_drill)
source_policies=$(count_policies c2pro_drill)
source_alembic=$(alembic_of c2pro_drill)
printf 'source tables=%s rows=%s policies=%s alembic=%s\n' \
  "${source_tables}" "${source_rows}" "${source_policies}" "${source_alembic}"
check "origen sembrado con datos sintéticos y RLS" "$([[ ${source_tables} -ge 4 && ${source_policies} -ge 2 ]] && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 2. Stub local de S3 y clave age desechable
# ---------------------------------------------------------------------------
printf 'drill_step=2_stub_s3\n'
python3 "${here}/s3_stub.py" --root "${WORK}/s3" --port "${S3PORT}" >"${WORK}/s3-stub.log" 2>&1 &
S3_PID=$!
ready=1
for _ in $(seq 1 50); do
  if (exec 3<>"/dev/tcp/127.0.0.1/${S3PORT}") 2>/dev/null; then ready=0; break; fi
  sleep 0.2
done
check "stub S3 escuchando en 127.0.0.1:${S3PORT}" "${ready}"

cat >"${WORK}/aws-config" <<'CFG'
[default]
s3 =
  addressing_style = path
CFG
export AWS_CONFIG_FILE="${WORK}/aws-config"

age-keygen -o "${WORK}/age.key" 2>/dev/null
AGE_PUBLIC="$(age-keygen -y "${WORK}/age.key")"
check "par de claves age generado (pública ${AGE_PUBLIC:0:12}...)" "$([[ "${AGE_PUBLIC}" == age1* ]] && echo 0 || echo 1)"

# Objetos antiguos y recientes para comprobar la retención de 14 días.
bucket_dir="${WORK}/s3/c2pro-backups/db-backups/piloto"
mkdir -p "${bucket_dir}"
for spec in "20261205T020000Z:20" "20261210T020000Z:15" "20261228T020000Z:2"; do
  stamp="${spec%%:*}"
  days="${spec##*:}"
  printf 'copia sintetica antigua %s\n' "${stamp}" >"${bucket_dir}/c2pro-piloto-${stamp}.dump.age"
  touch -d "${days} days ago" "${bucket_dir}/c2pro-piloto-${stamp}.dump.age"
done
old_objects=$(find "${bucket_dir}" -name 'c2pro-piloto-*.dump.age' | wc -l)
check "sembrados 3 objetos previos en el prefijo (1 dentro de retención)" "$([[ ${old_objects} -eq 3 ]] && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 3. Copia real con backup.sh
# ---------------------------------------------------------------------------
printf 'drill_step=3_backup\n'
if env BACKUP_DATABASE_URL="postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill" \
  AGE_PUBLIC_KEY="${AGE_PUBLIC}" \
  BACKUP_S3_ENDPOINT="http://127.0.0.1:${S3PORT}" \
  BACKUP_S3_BUCKET=c2pro-backups \
  BACKUP_S3_PREFIX=db-backups \
  BACKUP_ENV=piloto \
  RETENTION_DAYS=14 \
  BACKUP_WORKDIR="${WORK}/work-backup" \
  BACKUP_AWS_ACCESS_KEY_ID=drill \
  BACKUP_AWS_SECRET_ACCESS_KEY=drill \
  bash "${ops_dir}/backup.sh" >"${WORK}/backup.log" 2>&1; then
  backup_rc=0
else
  backup_rc=1
fi
cat "${WORK}/backup.log"
check "backup.sh termina con éxito" "${backup_rc}"

backup_key="$(sed -n 's/.*event=backup_ok .*key=\([^ ]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
check "el log declara event=backup_ok con clave" "$([[ -n "${backup_key}" ]] && echo 0 || echo 1)"

backup_sha="$(sed -n 's/.*event=backup_ok .*sha256=\([0-9a-f]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
object_file="${WORK}/s3/c2pro-backups/${backup_key}"
check "objeto presente en el bucket (${backup_key})" "$([[ -f "${object_file}" ]] && echo 0 || echo 1)"
check "metadatos .meta.json junto al objeto" "$([[ -f "${object_file}.meta.json" ]] && echo 0 || echo 1)"
check "huella del objeto coincide con la del log" \
  "$([[ "$(sha256sum "${object_file}" 2>/dev/null | awk '{print $1}')" == "${backup_sha}" ]] && echo 0 || echo 1)"
check "el objeto subido no contiene la cabecera PGDMP (va cifrado)" \
  "$(grep -qa 'PGDMP' "${object_file}" 2>/dev/null && echo 1 || echo 0)"

# Retención: sobrevive el de 2 días, se purgan el de 15 y el de 20.
kept_recent=$([[ -f "${bucket_dir}/c2pro-piloto-20261228T020000Z.dump.age" ]] && echo 1 || echo 0)
purged_15=$([[ -f "${bucket_dir}/c2pro-piloto-20261210T020000Z.dump.age" ]] && echo 1 || echo 0)
purged_20=$([[ -f "${bucket_dir}/c2pro-piloto-20261205T020000Z.dump.age" ]] && echo 1 || echo 0)
check "retención: conserva el objeto de 2 días" "$([[ ${kept_recent} -eq 1 ]] && echo 0 || echo 1)"
check "retención: purga el objeto de 15 días" "$([[ ${purged_15} -eq 0 ]] && echo 0 || echo 1)"
check "retención: purga el objeto de 20 días" "$([[ ${purged_20} -eq 0 ]] && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 4. Restauración real con restore.sh en una base nueva
# ---------------------------------------------------------------------------
printf 'drill_step=4_restore\n'
createdb c2pro_drill_restore
if env BACKUP_S3_ENDPOINT="http://127.0.0.1:${S3PORT}" \
  BACKUP_S3_BUCKET=c2pro-backups \
  BACKUP_AWS_ACCESS_KEY_ID=drill \
  BACKUP_AWS_SECRET_ACCESS_KEY=drill \
  bash "${ops_dir}/restore.sh" \
  --key "${backup_key}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_restore" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-restore" >"${WORK}/restore.log" 2>&1; then
  restore_rc=0
else
  restore_rc=1
fi
cat "${WORK}/restore.log"
check "restore.sh termina con éxito" "${restore_rc}"
check "el log declara event=restore_ok" "$(grep -q 'event=restore_ok' "${WORK}/restore.log" && echo 0 || echo 1)"

restored_tables=$(count_tables c2pro_drill_restore)
restored_rows=$(count_rows c2pro_drill_restore)
restored_policies=$(count_policies c2pro_drill_restore)
restored_alembic=$(alembic_of c2pro_drill_restore)
printf 'restored tables=%s rows=%s policies=%s alembic=%s\n' \
  "${restored_tables}" "${restored_rows}" "${restored_policies}" "${restored_alembic}"

check "mismo número de tablas que el origen (${source_tables})" \
  "$([[ "${restored_tables}" == "${source_tables}" ]] && echo 0 || echo 1)"
check "mismo número de filas que el origen (${source_rows})" \
  "$([[ "${restored_rows}" == "${source_rows}" ]] && echo 0 || echo 1)"
check "políticas RLS restauradas (${source_policies})" \
  "$([[ "${restored_policies}" == "${source_policies}" && ${restored_policies} -gt 0 ]] && echo 0 || echo 1)"
check "revisión de Alembic restaurada (${source_alembic})" \
  "$([[ "${restored_alembic}" == "${source_alembic}" ]] && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 5. Guardarraíles del destino
# ---------------------------------------------------------------------------
printf 'drill_step=5_guardrails\n'
createdb c2pro
if bash "${ops_dir}/restore.sh" --file "${object_file}" \
  --sha256 "${backup_sha}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg1" >"${WORK}/neg1.log" 2>&1; then
  neg1=1
else
  neg1=0
fi
check "rechaza una base con nombre no descartable" "${neg1}"
check "  motivo citado en el log: target_db_not_scratch" \
  "$(grep -q 'target_db_not_scratch' "${WORK}/neg1.log" && echo 0 || echo 1)"

if bash "${ops_dir}/restore.sh" --file "${object_file}" \
  --sha256 "${backup_sha}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg2" >"${WORK}/neg2.log" 2>&1; then
  neg2=1
else
  neg2=0
fi
check "rechaza una base destino que ya tiene tablas" "${neg2}"
check "  motivo citado en el log: target_not_empty" \
  "$(grep -q 'target_not_empty' "${WORK}/neg2.log" && echo 0 || echo 1)"

# La query de la URL puede cambiar el destino real: dbname= se rechaza.
createdb c2pro_drill_query
if bash "${ops_dir}/restore.sh" --file "${object_file}" \
  --sha256 "${backup_sha}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_query?dbname=c2pro" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg5" >"${WORK}/neg5.log" 2>&1; then
  neg5=1
else
  neg5=0
fi
check "rechaza una URL con dbname= en la query" "${neg5}"
check "  motivo citado en el log: target_url_forbidden_parameter" \
  "$(grep -q 'target_url_forbidden_parameter' "${WORK}/neg5.log" && echo 0 || echo 1)"
check "  no ha restaurado nada en esa base" \
  "$([[ "$(count_tables c2pro_drill_query)" == "0" ]] && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 5b. Integridad del artefacto: huella obligatoria, huella que no cuadra,
#     metadatos ausentes y objeto corrupto
# ---------------------------------------------------------------------------
printf 'drill_step=5b_integridad\n'
createdb c2pro_drill_nofp
if bash "${ops_dir}/restore.sh" --file "${object_file}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_nofp" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg6" >"${WORK}/neg6.log" 2>&1; then
  neg6=1
else
  neg6=0
fi
check "rechaza un fichero sin huella (--file sin --sha256)" "${neg6}"
check "  motivo citado en el log: missing_expected_sha256" \
  "$(grep -q 'missing_expected_sha256' "${WORK}/neg6.log" && echo 0 || echo 1)"
check "  no ha restaurado nada en la base destino" \
  "$([[ "$(count_tables c2pro_drill_nofp)" == "0" ]] && echo 0 || echo 1)"

createdb c2pro_drill_sha
if bash "${ops_dir}/restore.sh" --file "${object_file}" \
  --sha256 "0000000000000000000000000000000000000000000000000000000000000000" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_sha" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg3" >"${WORK}/neg3.log" 2>&1; then
  neg3=1
else
  neg3=0
fi
check "rechaza una huella sha256 que no coincide" "${neg3}"
check "  motivo citado en el log: sha256_mismatch" \
  "$(grep -q 'sha256_mismatch' "${WORK}/neg3.log" && echo 0 || echo 1)"
check "  no ha restaurado nada en la base destino" \
  "$([[ "$(count_tables c2pro_drill_sha)" == "0" ]] && echo 0 || echo 1)"

# Un desajuste de huella no se salta ni con --allow-unverified.
createdb c2pro_drill_mismatch
if bash "${ops_dir}/restore.sh" --file "${object_file}" --allow-unverified \
  --sha256 "0000000000000000000000000000000000000000000000000000000000000000" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_mismatch" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg9" >"${WORK}/neg9.log" 2>&1; then
  neg9=1
else
  neg9=0
fi
check "un desajuste de huella falla aunque se pase --allow-unverified" "${neg9}"
check "  motivo citado en el log: sha256_mismatch" \
  "$(grep -q 'sha256_mismatch' "${WORK}/neg9.log" && echo 0 || echo 1)"
check "  no ha restaurado nada en la base destino" \
  "$([[ "$(count_tables c2pro_drill_mismatch)" == "0" ]] && echo 0 || echo 1)"

# Objeto en el bucket sin su .meta.json: no hay huella que comparar.
sin_meta_key="db-backups/piloto/c2pro-piloto-sin-meta.dump.age"
cp "${object_file}" "${WORK}/s3/c2pro-backups/${sin_meta_key}"
createdb c2pro_drill_nometa
if env BACKUP_S3_ENDPOINT="http://127.0.0.1:${S3PORT}" \
  BACKUP_S3_BUCKET=c2pro-backups \
  BACKUP_AWS_ACCESS_KEY_ID=drill \
  BACKUP_AWS_SECRET_ACCESS_KEY=drill \
  bash "${ops_dir}/restore.sh" --key "${sin_meta_key}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_nometa" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg7" >"${WORK}/neg7.log" 2>&1; then
  neg7=1
else
  neg7=0
fi
check "rechaza un objeto sin metadatos (sin huella)" "${neg7}"
check "  deja constancia: meta_download_failed" \
  "$(grep -q 'meta_download_failed' "${WORK}/neg7.log" && echo 0 || echo 1)"
check "  motivo citado en el log: missing_expected_sha256" \
  "$(grep -q 'missing_expected_sha256' "${WORK}/neg7.log" && echo 0 || echo 1)"

# --allow-unverified sí restaura, y deja el rastro en el log.
createdb c2pro_drill_unverified
if bash "${ops_dir}/restore.sh" --file "${object_file}" --allow-unverified \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_unverified" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg8" >"${WORK}/neg8.log" 2>&1; then
  neg8=0
else
  neg8=1
fi
check "--allow-unverified restaura sin huella" "${neg8}"
check "  y lo deja escrito: restore_unverified" \
  "$(grep -q 'restore_unverified' "${WORK}/neg8.log" && echo 0 || echo 1)"
check "  restauración marcada como no verificada" \
  "$(grep -q 'verified=no' "${WORK}/neg8.log" && echo 0 || echo 1)"

# Objeto truncado: el cifrado ya no se puede abrir (con --allow-unverified para
# que llegue al descifrado y no se pare antes en la huella).
head -c 64 "${object_file}" >"${WORK}/corrupto.dump.age"
createdb c2pro_drill_corrupto
if bash "${ops_dir}/restore.sh" --file "${WORK}/corrupto.dump.age" --allow-unverified \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_drill_corrupto" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-neg4" >"${WORK}/neg4.log" 2>&1; then
  neg4=1
else
  neg4=0
fi
check "rechaza un objeto cifrado truncado" "${neg4}"
check "  motivo citado en el log: age_decrypt_error" \
  "$(grep -q 'age_decrypt_error' "${WORK}/neg4.log" && echo 0 || echo 1)"

# ---------------------------------------------------------------------------
# 6. Resumen
# ---------------------------------------------------------------------------
printf '\nDRILL backup_key=%s\n' "${backup_key}"
printf 'DRILL source tables=%s rows=%s policies=%s alembic=%s\n' \
  "${source_tables}" "${source_rows}" "${source_policies}" "${source_alembic}"
printf 'DRILL restored tables=%s rows=%s policies=%s alembic=%s\n' \
  "${restored_tables}" "${restored_rows}" "${restored_policies}" "${restored_alembic}"
if (( fail == 0 )); then
  printf 'DRILL RESULT: PASS (checks=%d)\n' "${pass}"
  exit 0
fi
printf 'DRILL RESULT: FAIL (pass=%d fail=%d)\n' "${pass}" "${fail}"
exit 1
