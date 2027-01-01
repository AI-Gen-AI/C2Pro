#!/usr/bin/env bash
# Arranque del contenedor de copias de seguridad (plan M-4).
#
# Modo normal: una copia y salir. Es lo que usa Railway con cronSchedule: el
# contenedor se levanta en cada ejecución programada y termina.
#
# Modo bucle (RUN_MODE=loop): si algún día se prefiere un servicio siempre
# encendido en vez del planificador de Railway, repite la copia cada
# LOOP_INTERVAL_SECONDS (86400 por defecto) sin salir.
set -Eeuo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${RUN_MODE:-once}" == "loop" ]]; then
  interval="${LOOP_INTERVAL_SECONDS:-86400}"
  while true; do
    "${here}/backup.sh" || printf '%s event=backup_loop_iteration_failed\n' \
      "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    sleep "${interval}"
  done
fi

exec "${here}/backup.sh"
