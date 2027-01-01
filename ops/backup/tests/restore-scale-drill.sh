#!/usr/bin/env bash
# Ensayo de copia y restauración a escala (plan M-4).
#
# El ensayo normal (restore-drill.sh) demuestra que el ciclo funciona con un
# esquema pequeño. Este mide lo otro: cuánto tarda de verdad una base del tamaño
# del piloto, para poder hablar de RTO con números en vez de con "minutos".
#
# Hace lo mismo que el ensayo normal, pero siembra una base con documentos de
# tamaño realista, y compara origen y destino con una huella de contenido (no
# solo con el número de filas). Todos los datos son sintéticos.
#
#   PGBIN=/usr/lib/postgresql/17/bin ops/backup/tests/restore-scale-drill.sh
#
# Variables (todas opcionales):
#   SCALE_TENANTS       inquilinos sintéticos (20)
#   SCALE_DOCUMENTS     documentos con texto (1000)
#   SCALE_DOCUMENT_KB   KB de texto por documento (200)
#   SCALE_ANALYSES      análisis (20000)
#   KEEP_WORK=1         conserva el directorio de trabajo
#
# Requiere: binarios de PostgreSQL, age, age-keygen, aws (awscli) y python3.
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

TENANTS="${SCALE_TENANTS:-20}"
DOCUMENTS="${SCALE_DOCUMENTS:-1000}"
DOCUMENT_KB="${SCALE_DOCUMENT_KB:-200}"
ANALYSES="${SCALE_ANALYSES:-20000}"
# 32 caracteres por md5; cuántas veces repetirlo para llegar a DOCUMENT_KB.
REPEAT=$(( DOCUMENT_KB * 1024 / 32 ))

WORK="$(mktemp -d /tmp/c2pro-backup-scale.XXXXXX)"
PGPORT="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')"
S3PORT="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')"
S3_PID=""
PG_STARTED=0
pass=0
fail=0

check() {
  if [[ "$2" == "0" ]]; then
    printf 'CHECK %-56s PASS\n' "$1"
    pass=$(( pass + 1 ))
  else
    printf 'CHECK %-56s FAIL\n' "$1"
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

q() { psql "$1" -X -A -t -c "$2"; }
fingerprint() { # huella de contenido de la base indicada
  local url="$1"
  local docs tenants analyses policies indexes alembic
  docs=$(q "${url}" "select count(*)||';'||coalesce(sum(length(content_text)),0)||';'||coalesce(md5(string_agg(id::text||':'||sha256, ',' order by id)),'-') from documents")
  tenants=$(q "${url}" "select count(*) from tenants")
  analyses=$(q "${url}" "select count(*) from analyses")
  policies=$(q "${url}" "select count(*) from pg_policies")
  indexes=$(q "${url}" "select count(*) from pg_indexes where schemaname='public'")
  alembic=$(q "${url}" "select version_num from alembic_version" 2>/dev/null || echo "n/a")
  printf '%s|%s|%s|%s|%s|%s' "${docs}" "${tenants}" "${analyses}" "${policies}" "${indexes}" "${alembic}"
}

printf 'scale_step=1_initdb\n'
initdb -D "${WORK}/pgdata" -U postgres --auth=trust >"${WORK}/initdb.log" 2>&1
pg_ctl -D "${WORK}/pgdata" -l "${WORK}/postgres.log" -w -o \
  "-p ${PGPORT} -k ${WORK} -c listen_addresses=127.0.0.1 -c fsync=off -c full_page_writes=off -c shared_buffers=256MB" \
  start >/dev/null
PG_STARTED=1
export PGHOST=127.0.0.1 PGPORT="${PGPORT}" PGUSER=postgres PGDATABASE=postgres

printf 'scale_step=2_sembrar\n'
createdb c2pro_scale
psql -d c2pro_scale -X -v ON_ERROR_STOP=1 -q -f "${here}/seed-drill.sql"

# Documentos con texto aleatorio del tamaño pedido: así el volcado no se
# comprime (el texto OCR real comprime algo, así que esto es el caso peor) y el
# tamaño de la base y del objeto son los de una base de verdad.
python3 - "${PGPORT}" "${WORK}" "${TENANTS}" "${DOCUMENTS}" "${DOCUMENT_KB}" <<'SEEDPY'
import binascii
import os
import subprocess
import sys
import uuid

port, work, tenants, documents, doc_kb = sys.argv[1:6]
tenants, documents, doc_kb = int(tenants), int(documents), int(doc_kb)
hex_chars = doc_kb * 1024


def psql(sql, *extra):
    return subprocess.run(
        ["psql", "-h", "127.0.0.1", "-p", port, "-U", "postgres",
         "-d", "c2pro_scale", "-X", "-A", "-t", *extra, "-c", sql],
        check=True, capture_output=True, text=True).stdout


ids = psql("select id from tenants order by id").split()
while len(ids) < tenants:
    new_id = str(uuid.uuid4())
    psql("insert into tenants (id, name) values ('%s', 'Constructora sintetica %d')"
         % (new_id, len(ids) + 1))
    ids.append(new_id)

path = os.path.join(work, "documents.tsv")
with open(path, "w", encoding="utf-8") as handle:
    for n in range(1, documents + 1):
        content = binascii.hexlify(os.urandom(hex_chars // 2)).decode()
        handle.write("\t".join([
            str(uuid.uuid4()),
            ids[n % len(ids)],
            "Documento sintetico %d" % n,
            "%064x" % ((n * 2654435761) % (1 << 256)),
            content,
        ]) + "\n")
print("scale tsv bytes=%d" % os.path.getsize(path))
SEEDPY

psql -d c2pro_scale -X -v ON_ERROR_STOP=1 -q \
  -c "\\copy documents (id, tenant_id, title, sha256, content_text) from '${WORK}/documents.tsv'"
psql -d c2pro_scale -X -v ON_ERROR_STOP=1 -q <<SQL
insert into analyses (id, document_id, status, findings)
  select gen_random_uuid(), d.id, 'analizado', jsonb_build_object('plazos', 2, 'importes', 3)
  from documents d limit ${ANALYSES};
SQL

db_size=$(q postgres "select pg_database_size('c2pro_scale')")
source_fp=$(fingerprint c2pro_scale)
printf 'scale source db_size_bytes=%s fingerprint=%s\n' "${db_size}" "${source_fp}"
check "origen sembrado a escala (${DOCUMENTS} documentos de ${DOCUMENT_KB} KB)" \
  "$([[ "$(q c2pro_scale "select count(*) from documents")" -ge ${DOCUMENTS} ]] && echo 0 || echo 1)"

printf 'scale_step=3_stub_s3\n'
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

printf 'scale_step=4_backup\n'
backup_start=$(date -u +%s%3N)
if env BACKUP_DATABASE_URL="postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_scale" \
  AGE_PUBLIC_KEY="${AGE_PUBLIC}" \
  BACKUP_S3_ENDPOINT="http://127.0.0.1:${S3PORT}" \
  BACKUP_S3_BUCKET=c2pro-backups \
  BACKUP_S3_PREFIX=db-backups \
  BACKUP_ENV=piloto \
  RETENTION_DAYS=14 \
  BACKUP_WORKDIR="${WORK}/work-backup" \
  BACKUP_AWS_ACCESS_KEY_ID=scale \
  BACKUP_AWS_SECRET_ACCESS_KEY=scale \
  bash "${ops_dir}/backup.sh" >"${WORK}/backup.log" 2>&1; then
  backup_rc=0
else
  backup_rc=1
fi
backup_wall_ms=$(( $(date -u +%s%3N) - backup_start ))
cat "${WORK}/backup.log"
check "backup.sh termina con éxito con la base a escala" "${backup_rc}"

backup_key="$(sed -n 's/.*event=backup_ok .*key=\([^ ]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
backup_sha="$(sed -n 's/.*event=backup_ok .*sha256=\([0-9a-f]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
plain_bytes="$(sed -n 's/.*event=backup_ok .*plain_bytes=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
enc_bytes="$(sed -n 's/.*event=backup_ok env=[^ ]* key=[^ ]* bytes=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
dump_ms="$(sed -n 's/.*event=backup_ok .*dump_ms=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
encrypt_ms="$(sed -n 's/.*event=backup_ok .*encrypt_ms=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
upload_ms="$(sed -n 's/.*event=backup_ok .*upload_ms=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
prune_ms="$(sed -n 's/.*event=backup_ok .*prune_ms=\([0-9]*\).*/\1/p' "${WORK}/backup.log" | tail -1)"
object_file="${WORK}/s3/c2pro-backups/${backup_key}"
check "objeto y metadatos presentes en el bucket" \
  "$([[ -f "${object_file}" && -f "${object_file}.meta.json" ]] && echo 0 || echo 1)"
check "huella del objeto coincide con la del log" \
  "$([[ "$(sha256sum "${object_file}" 2>/dev/null | awk '{print $1}')" == "${backup_sha}" ]] && echo 0 || echo 1)"
check "el objeto subido va cifrado (sin cabecera PGDMP)" \
  "$(grep -qa 'PGDMP' "${object_file}" 2>/dev/null && echo 1 || echo 0)"

printf 'scale_step=5_restore\n'
createdb c2pro_scale_restore
restore_start=$(date -u +%s%3N)
if env BACKUP_S3_ENDPOINT="http://127.0.0.1:${S3PORT}" \
  BACKUP_S3_BUCKET=c2pro-backups \
  BACKUP_AWS_ACCESS_KEY_ID=scale \
  BACKUP_AWS_SECRET_ACCESS_KEY=scale \
  bash "${ops_dir}/restore.sh" \
  --key "${backup_key}" \
  --target-url "postgresql://postgres@127.0.0.1:${PGPORT}/c2pro_scale_restore" \
  --identity-file "${WORK}/age.key" \
  --workdir "${WORK}/work-restore" >"${WORK}/restore.log" 2>&1; then
  restore_rc=0
else
  restore_rc=1
fi
restore_wall_ms=$(( $(date -u +%s%3N) - restore_start ))
grep -v '^table=' "${WORK}/restore.log" || true
check "restore.sh termina con éxito con la base a escala" "${restore_rc}"

download_ms="$(sed -n 's/.*event=restore_ok .*download_ms=\([0-9]*\).*/\1/p' "${WORK}/restore.log" | tail -1)"
decrypt_ms="$(sed -n 's/.*event=restore_ok .*decrypt_ms=\([0-9]*\).*/\1/p' "${WORK}/restore.log" | tail -1)"
restore_ms="$(sed -n 's/.*event=restore_ok .*restore_ms=\([0-9]*\).*/\1/p' "${WORK}/restore.log" | tail -1)"
verify_ms="$(sed -n 's/.*event=restore_ok .*verify_ms=\([0-9]*\).*/\1/p' "${WORK}/restore.log" | tail -1)"

restored_fp=$(fingerprint c2pro_scale_restore)
printf 'scale restored fingerprint=%s\n' "${restored_fp}"

IFS='|' read -r s_docs s_tenants s_analyses s_policies s_indexes s_alembic <<<"${source_fp}"
IFS='|' read -r r_docs r_tenants r_analyses r_policies r_indexes r_alembic <<<"${restored_fp}"
s_docs_short="${s_docs//;/ · }"
printf 'scale source documents=%s tenants=%s analyses=%s policies=%s indexes=%s alembic=%s\n' \
  "${s_docs_short}" "${s_tenants}" "${s_analyses}" "${s_policies}" "${s_indexes}" "${s_alembic}"
check "misma huella de documentos (filas|bytes|md5)" "$([[ "${s_docs}" == "${r_docs}" ]] && echo 0 || echo 1)"
check "mismo número de inquilinos (${s_tenants})" "$([[ "${s_tenants}" == "${r_tenants}" ]] && echo 0 || echo 1)"
check "mismo número de análisis (${s_analyses})" "$([[ "${s_analyses}" == "${r_analyses}" ]] && echo 0 || echo 1)"
check "mismas políticas RLS (${s_policies})" \
  "$([[ "${s_policies}" == "${r_policies}" && "${r_policies}" -gt 0 ]] && echo 0 || echo 1)"
check "mismos índices (${s_indexes})" "$([[ "${s_indexes}" == "${r_indexes}" ]] && echo 0 || echo 1)"
check "misma revisión de Alembic (${s_alembic})" "$([[ "${s_alembic}" == "${r_alembic}" ]] && echo 0 || echo 1)"

# Contenido real: una muestra de filas del destino tiene que ser idéntica.
muestra_ok=0
if [[ -n "${DOCUMENTS}" ]]; then
  src_row=$(q c2pro_scale "select md5(content_text) from documents order by id limit 1")
  dst_row=$(q c2pro_scale_restore "select md5(content_text) from documents order by id limit 1")
  [[ -n "${src_row}" && "${src_row}" == "${dst_row}" ]] && muestra_ok=1
fi
check "una fila concreta tiene el mismo contenido en origen y destino" \
  "$([[ ${muestra_ok} -eq 1 ]] && echo 0 || echo 1)"

printf '\n'
printf 'MEASURE db_size_bytes=%s\n' "${db_size}"
printf 'MEASURE dump_bytes=%s enc_bytes=%s\n' "${plain_bytes}" "${enc_bytes}"
printf 'MEASURE backup wall_ms=%s dump_ms=%s encrypt_ms=%s upload_ms=%s prune_ms=%s\n' \
  "${backup_wall_ms}" "${dump_ms}" "${encrypt_ms}" "${upload_ms}" "${prune_ms}"
printf 'MEASURE restore wall_ms=%s download_ms=%s decrypt_ms=%s restore_ms=%s verify_ms=%s\n' \
  "${restore_wall_ms}" "${download_ms}" "${decrypt_ms}" "${restore_ms}" "${verify_ms}"
python3 - "${plain_bytes}" "${dump_ms}" "${restore_ms}" "${restore_wall_ms}" <<'PY'
import sys
plain, dump_ms, restore_ms, restore_wall_ms = (int(x) for x in sys.argv[1:5])
mb = plain / 1_000_000
print("MEASURE throughput dump_mb_s=%.1f restore_mb_s=%.1f" % (
    mb / (dump_ms / 1000), mb / (restore_ms / 1000)))
print("MEASURE rto_seconds_for_this_db=%.1f" % (restore_wall_ms / 1000))
PY

if (( fail == 0 )); then
  printf '\nSCALE DRILL RESULT: PASS (checks=%d)\n' "${pass}"
  exit 0
fi
printf '\nSCALE DRILL RESULT: FAIL (pass=%d fail=%d)\n' "${pass}" "${fail}"
exit 1
