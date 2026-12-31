#!/usr/bin/env bash
# Restauración de una copia de seguridad cifrada de la base del piloto C2Pro.
#
# Descarga el objeto de R2 (o usa un fichero local), comprueba la huella del
# volcado, lo descifra con la clave privada de age y lo restaura en la base
# destino. Se niega a escribir en una base que no parezca de usar y tirar ni en
# una base que ya tenga tablas, salvo que se pase --force.
#
#   restore.sh --key db-backups/piloto/c2pro-piloto-20261230T020000Z.dump.age \
#              --target-url postgresql://postgres@127.0.0.1:5432/c2pro_restore \
#              --identity-file /ruta/age.key
#
#   restore.sh --file /tmp/copia.dump.age --target-url ... --identity-file ...
#
# Variables de entorno para --key (las mismas que la copia, nunca en el repo):
#   BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_AWS_ACCESS_KEY_ID,
#   BACKUP_AWS_SECRET_ACCESS_KEY, BACKUP_S3_REGION (auto)
#
# Opciones: --sha256 HEX (huella esperada; si falta se toma del .meta.json del
# objeto), --no-owner, --clean, --force, --workdir DIR.
set -Eeuo pipefail

WORKDIR="${BACKUP_WORKDIR:-/tmp/c2pro-restore}"
KEY=""
FILE=""
TARGET_URL=""
IDENTITY_FILE=""
EXPECTED_SHA=""
RESTORE_FLAGS=()
FORCE=0

log() { printf '%s event=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
fail() { log "restore_failed reason=$1"; exit 1; }
now_ms() { date -u +%s%3N; }

usage() {
  sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while (( $# > 0 )); do
  case "$1" in
    --key) KEY="${2:-}"; shift 2 ;;
    --file) FILE="${2:-}"; shift 2 ;;
    --target-url) TARGET_URL="${2:-}"; shift 2 ;;
    --identity-file) IDENTITY_FILE="${2:-}"; shift 2 ;;
    --sha256) EXPECTED_SHA="${2:-}"; shift 2 ;;
    --no-owner) RESTORE_FLAGS+=(--no-owner --no-privileges); shift ;;
    --clean) RESTORE_FLAGS+=(--clean --if-exists); shift ;;
    --force) FORCE=1; shift ;;
    --workdir) WORKDIR="${2:-}"; shift 2 ;;
    -h | --help) usage 0 ;;
    *) fail "unknown_option:$1" ;;
  esac
done

[[ -n "${TARGET_URL}" ]] || fail missing_target_url
[[ -n "${IDENTITY_FILE}" ]] || fail missing_identity_file
[[ -f "${IDENTITY_FILE}" ]] || fail identity_file_not_found
[[ -n "${KEY}" || -n "${FILE}" ]] || fail missing_key_or_file
command -v age >/dev/null || fail age_not_found
command -v pg_restore >/dev/null || fail pg_restore_not_found
command -v psql >/dev/null || fail psql_not_found

export PGCONNECT_TIMEOUT=15
umask 077
mkdir -p "${WORKDIR}"
enc="${WORKDIR}/restore.dump.age"
plain="${WORKDIR}/restore.dump.custom"
trap 'rm -f "${plain}" "${enc}" "${WORKDIR}/restore.meta.json" 2>/dev/null || true' EXIT

started=$(now_ms)

# ---------------------------------------------------------------------------
# 1. Origen: fichero local o descarga desde R2
# ---------------------------------------------------------------------------
if [[ -n "${FILE}" ]]; then
  [[ -f "${FILE}" ]] || fail file_not_found
  cp "${FILE}" "${enc}"
else
  for name in BACKUP_S3_ENDPOINT BACKUP_S3_BUCKET BACKUP_AWS_ACCESS_KEY_ID BACKUP_AWS_SECRET_ACCESS_KEY; do
    [[ -n "${!name:-}" ]] || fail "missing_env:${name}"
  done
  export AWS_ACCESS_KEY_ID="${BACKUP_AWS_ACCESS_KEY_ID}"
  export AWS_SECRET_ACCESS_KEY="${BACKUP_AWS_SECRET_ACCESS_KEY}"
  export AWS_DEFAULT_REGION="${BACKUP_S3_REGION:-auto}"
  export AWS_PAGER=""
  aws_s3() { aws --endpoint-url "${BACKUP_S3_ENDPOINT}" --region "${BACKUP_S3_REGION:-auto}" "$@"; }
  aws_s3 s3 cp --only-show-errors "s3://${BACKUP_S3_BUCKET}/${KEY}" "${enc}" || fail download_error
  if [[ -z "${EXPECTED_SHA}" ]] && aws_s3 s3 cp --only-show-errors \
    "s3://${BACKUP_S3_BUCKET}/${KEY}.meta.json" "${WORKDIR}/restore.meta.json" 2>/dev/null; then
    EXPECTED_SHA=$(grep -o '"sha256":"[0-9a-f]*"' "${WORKDIR}/restore.meta.json" | cut -d'"' -f4 || true)
  fi
fi

download_ms=$(( $(now_ms) - started ))

actual_sha=$(sha256sum "${enc}" | awk '{print $1}')
if [[ -n "${EXPECTED_SHA}" && "${EXPECTED_SHA}" != "${actual_sha}" ]]; then
  fail "sha256_mismatch:expected=${EXPECTED_SHA},actual=${actual_sha}"
fi

# ---------------------------------------------------------------------------
# 2. Descifrado y comprobación del índice del volcado
# ---------------------------------------------------------------------------
decrypt_started=$(now_ms)
age --decrypt --identity "${IDENTITY_FILE}" --output "${plain}" "${enc}" \
  || fail age_decrypt_error

toc_entries=$(pg_restore --list "${plain}" | grep -c '^[0-9]' || true)
(( toc_entries > 0 )) || fail dump_toc_empty
decrypt_ms=$(( $(now_ms) - decrypt_started ))

# ---------------------------------------------------------------------------
# 3. Guardarraíles del destino
# ---------------------------------------------------------------------------
dbname="${TARGET_URL##*/}"
dbname="${dbname%%\?*}"
[[ -n "${dbname}" ]] || fail cannot_read_target_dbname
if [[ ! "${dbname}" =~ (restore|scratch|drill|descartable|tirar|test) ]] && (( FORCE == 0 )); then
  fail "target_db_not_scratch:${dbname}"
fi

existing_tables=$(psql "${TARGET_URL}" -X -A -t -c \
  "select count(*) from pg_tables where schemaname not in ('pg_catalog','information_schema')") \
  || fail target_unreachable
existing_tables="${existing_tables//[[:space:]]/}"
if [[ "${existing_tables}" != "0" ]] && (( FORCE == 0 )); then
  fail "target_not_empty:tables=${existing_tables}"
fi

# ---------------------------------------------------------------------------
# 4. Restauración y verificación
# ---------------------------------------------------------------------------
restore_started=$(now_ms)
pg_restore --dbname="${TARGET_URL}" --single-transaction --exit-on-error \
  --no-password "${RESTORE_FLAGS[@]+"${RESTORE_FLAGS[@]}"}" "${plain}" \
  || fail pg_restore_error
restore_ms=$(( $(now_ms) - restore_started ))

verify_started=$(now_ms)
tables=$(psql "${TARGET_URL}" -X -A -t -c "select count(*) from pg_tables where schemaname='public'")
policies=$(psql "${TARGET_URL}" -X -A -t -c "select count(*) from pg_policies")
alembic=$(psql "${TARGET_URL}" -X -A -t -c "select version_num from alembic_version" 2>/dev/null || echo "n/a")
alembic="${alembic//[[:space:]]/}"

rows=0
while read -r table; do
  [[ -n "${table}" ]] || continue
  count=$(psql "${TARGET_URL}" -X -A -t -c "select count(*) from \"${table}\"")
  rows=$(( rows + count ))
  printf 'table=%s rows=%s\n' "${table}" "${count}"
done < <(psql "${TARGET_URL}" -X -A -t -c \
  "select tablename from pg_tables where schemaname='public' order by 1")

verify_ms=$(( $(now_ms) - verify_started ))
total_ms=$(( $(now_ms) - started ))
elapsed=$(( total_ms / 1000 ))
log "restore_ok target_db=${dbname} tables=${tables} rows=${rows} policies=${policies} alembic=${alembic} toc_entries=${toc_entries} sha256=${actual_sha} elapsed_s=${elapsed} download_ms=${download_ms} decrypt_ms=${decrypt_ms} restore_ms=${restore_ms} verify_ms=${verify_ms} total_ms=${total_ms}"
