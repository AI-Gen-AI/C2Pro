#!/usr/bin/env bash
# Copia de seguridad de la base de datos del piloto C2Pro (plan de mejoras M-4).
#
# Flujo: pg_dump -Fc -> comprobación del índice del volcado -> cifrado con age
# (clave pública) -> subida a R2 (S3 compatible) bajo un prefijo propio ->
# purga de los objetos que superan RETENTION_DAYS.
#
# Pensado para el servicio programado de Railway (ops/backup/railway.json): el
# contenedor arranca, hace una copia y termina. También se puede lanzar a mano:
#
#   BACKUP_DATABASE_URL=... AGE_PUBLIC_KEY=age1... BACKUP_S3_ENDPOINT=... \
#   BACKUP_S3_BUCKET=... BACKUP_AWS_ACCESS_KEY_ID=... \
#   BACKUP_AWS_SECRET_ACCESS_KEY=... ./backup.sh
#
# Variables obligatorias:
#   BACKUP_DATABASE_URL, AGE_PUBLIC_KEY, BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET,
#   BACKUP_AWS_ACCESS_KEY_ID, BACKUP_AWS_SECRET_ACCESS_KEY
# Variables opcionales:
#   BACKUP_S3_PREFIX (db-backups), BACKUP_ENV (piloto), BACKUP_S3_REGION (auto),
#   RETENTION_DAYS (14), BACKUP_WORKDIR (/tmp/c2pro-backup)
#
# No imprime nunca la cadena de conexión ni credenciales. El log va a stdout en
# líneas clave=valor para que Railway y el orquestador lo puedan citar.
set -Eeuo pipefail

PREFIX="${BACKUP_S3_PREFIX:-db-backups}"
ENV_NAME="${BACKUP_ENV:-piloto}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
WORKDIR="${BACKUP_WORKDIR:-/tmp/c2pro-backup}"
OBJECT_PREFIX="${PREFIX}/${ENV_NAME}"

log() { printf '%s event=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
fail() { log "backup_failed reason=$1"; exit 1; }
now_ms() { date -u +%s%3N; }

require_env() {
  local name value
  for name in "$@"; do
    value="${!name:-}"
    [[ -n "$value" ]] || fail "missing_env:${name}"
  done
}

cleanup() {
  rm -f "${WORKDIR}/dump.custom" "${WORKDIR}/dump.age" 2>/dev/null || true
}
trap cleanup EXIT

aws_s3() {
  aws --endpoint-url "${BACKUP_S3_ENDPOINT}" --region "${BACKUP_S3_REGION:-auto}" "$@"
}

prune_old_objects() {
  local cutoff list key last_modified ts stale=()
  cutoff=$(( $(date -u +%s) - RETENTION_DAYS * 86400 ))
  list=$(aws_s3 s3api list-objects-v2 \
    --bucket "${BACKUP_S3_BUCKET}" \
    --prefix "${OBJECT_PREFIX}/" \
    --query 'Contents[].[Key,LastModified]' \
    --output text) || return 1
  while IFS=$'\t' read -r key last_modified; do
    [[ -n "${key:-}" ]] || continue
    case "${key}" in
      *.dump.age | *.dump.age.meta.json) ;;
      *) continue ;;
    esac
    ts=$(date -u -d "${last_modified}" +%s 2>/dev/null || echo "")
    [[ -n "${ts}" ]] || continue
    if (( ts < cutoff )); then
      stale+=("${key}")
    fi
  done <<< "${list}"

  if (( ${#stale[@]} > 0 )); then
    local payload
    payload=$(printf '{"Objects":[%s],"Quiet":true}' \
      "$(printf '{"Key":"%s"},' "${stale[@]}" | sed 's/,$//')")
    # delete-objects puede devolver 200 con objetos que no borró: se miran.
    delete_errors=$(aws_s3 s3api delete-objects --bucket "${BACKUP_S3_BUCKET}" \
      --delete "${payload}" --query 'Errors' --output text 2>&1) || return 1
    if [[ -n "${delete_errors}" && "${delete_errors}" != "None" ]]; then
      printf 'delete_errors=%s\n' "${delete_errors}" >&2
      return 1
    fi
  fi
  printf '%s' "${#stale[@]}"
}

# ---------------------------------------------------------------------------
# 0. Configuracion
# ---------------------------------------------------------------------------
require_env BACKUP_DATABASE_URL AGE_PUBLIC_KEY BACKUP_S3_ENDPOINT \
  BACKUP_S3_BUCKET BACKUP_AWS_ACCESS_KEY_ID BACKUP_AWS_SECRET_ACCESS_KEY

[[ "${ENV_NAME}" =~ ^[a-z0-9][a-z0-9-]*$ ]] || fail "invalid_backup_env:${ENV_NAME}"
[[ "${RETENTION_DAYS}" =~ ^[0-9]+$ ]] || fail "invalid_retention_days:${RETENTION_DAYS}"
(( RETENTION_DAYS >= 1 )) || fail "invalid_retention_days:${RETENTION_DAYS}"
[[ "${AGE_PUBLIC_KEY}" == age1* ]] || fail invalid_age_public_key

command -v pg_dump >/dev/null || fail pg_dump_not_found
command -v pg_restore >/dev/null || fail pg_restore_not_found
command -v psql >/dev/null || fail psql_not_found
command -v age >/dev/null || fail age_not_found
command -v aws >/dev/null || fail awscli_not_found

export AWS_ACCESS_KEY_ID="${BACKUP_AWS_ACCESS_KEY_ID}"
export AWS_SECRET_ACCESS_KEY="${BACKUP_AWS_SECRET_ACCESS_KEY}"
export AWS_DEFAULT_REGION="${BACKUP_S3_REGION:-auto}"
export AWS_PAGER=""
export PGCONNECT_TIMEOUT=15

umask 077
mkdir -p "${WORKDIR}"
chmod 700 "${WORKDIR}"
plain="${WORKDIR}/dump.custom"
enc="${WORKDIR}/dump.age"

# ---------------------------------------------------------------------------
# 1. El cliente de volcado no puede ser mas antiguo que el servidor
# ---------------------------------------------------------------------------
client_major=$(pg_dump --version | awk '{print $3}' | cut -d. -f1)
server_num=$(psql "${BACKUP_DATABASE_URL}" -X -A -t -c 'show server_version_num' 2>/dev/null || true)
[[ "${server_num}" =~ ^[0-9]+$ ]] || fail database_unreachable
server_major=$(( server_num / 10000 ))
if (( client_major < server_major )); then
  fail "pg_dump_too_old:client=${client_major},server=${server_major}"
fi

# ---------------------------------------------------------------------------
# 2. Volcado en formato custom y comprobacion del indice
# ---------------------------------------------------------------------------
started=$(now_ms)
pg_dump --dbname="${BACKUP_DATABASE_URL}" --format=custom --compress=6 \
  --no-password --file="${plain}" || fail pg_dump_error
dump_ms=$(( $(now_ms) - started ))

plain_bytes=$(stat -c %s "${plain}")
(( plain_bytes > 0 )) || fail empty_dump

toc_entries=$(pg_restore --list "${plain}" | grep -c '^[0-9]' || true)
(( toc_entries > 0 )) || fail dump_toc_empty

# ---------------------------------------------------------------------------
# 3. Cifrado con age y huella del artefacto
# ---------------------------------------------------------------------------
encrypt_started=$(now_ms)
age --encrypt --recipient "${AGE_PUBLIC_KEY}" --output "${enc}" "${plain}" \
  || fail age_encrypt_error
encrypt_ms=$(( $(now_ms) - encrypt_started ))
sha256=$(sha256sum "${enc}" | awk '{print $1}')
enc_bytes=$(stat -c %s "${enc}")
(( enc_bytes > 0 )) || fail empty_ciphertext

# ---------------------------------------------------------------------------
# 4. Subida a R2 bajo el prefijo propio
# ---------------------------------------------------------------------------
created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
stamp=$(date -u +%Y%m%dT%H%M%SZ)
key="${OBJECT_PREFIX}/c2pro-${ENV_NAME}-${stamp}.dump.age"
meta_key="${key}.meta.json"
meta="${WORKDIR}/meta.json"

printf '{"env":"%s","created_at":"%s","key":"%s","bytes":%s,"sha256":"%s","toc_entries":%s,"format":"custom","pg_dump_major":%s,"server_version_num":%s,"retention_days":%s}\n' \
  "${ENV_NAME}" "${created_at}" "${key}" "${enc_bytes}" "${sha256}" "${toc_entries}" \
  "${client_major}" "${server_num}" "${RETENTION_DAYS}" > "${meta}"

upload_started=$(now_ms)
aws_s3 s3 cp --only-show-errors "${enc}" "s3://${BACKUP_S3_BUCKET}/${key}" \
  || fail upload_error
aws_s3 s3 cp --only-show-errors "${meta}" "s3://${BACKUP_S3_BUCKET}/${meta_key}" \
  || fail upload_meta_error

remote_bytes=$(aws_s3 s3api head-object --bucket "${BACKUP_S3_BUCKET}" --key "${key}" \
  --query 'ContentLength' --output text 2>/dev/null || echo "")
[[ "${remote_bytes}" == "${enc_bytes}" ]] || fail "upload_size_mismatch:local=${enc_bytes},remote=${remote_bytes}"
upload_ms=$(( $(now_ms) - upload_started ))

# ---------------------------------------------------------------------------
# 5. Retencion
# ---------------------------------------------------------------------------
prune_started=$(now_ms)
pruned=$(prune_old_objects) || fail retention_delete_failed
prune_ms=$(( $(now_ms) - prune_started ))

total_ms=$(( $(now_ms) - started ))
elapsed=$(( total_ms / 1000 ))
log "backup_ok env=${ENV_NAME} key=${key} bytes=${enc_bytes} plain_bytes=${plain_bytes} sha256=${sha256} toc_entries=${toc_entries} pruned=${pruned} retention_days=${RETENTION_DAYS} elapsed_s=${elapsed} dump_ms=${dump_ms} encrypt_ms=${encrypt_ms} upload_ms=${upload_ms} prune_ms=${prune_ms} total_ms=${total_ms}"
