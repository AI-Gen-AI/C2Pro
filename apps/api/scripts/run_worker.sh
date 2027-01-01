#!/bin/bash
set -euo pipefail

echo "[run_worker.sh] Waiting for database schema readiness..."
python scripts/wait_for_schema.py

# Two Celery worker processes in ONE container (no extra Railway service):
#
#   main         document_ingestion, document_analysis, document_parsing (legacy
#                drain), concurrency CELERY_CONCURRENCY (default 2)
#   maintenance  maintenance only (beat reconcilers, snapshots, HITL reconcile),
#                concurrency CELERY_MAINTENANCE_CONCURRENCY (default 1)
#
# The dedicated maintenance process means two long parses/analyses can never
# starve the reconcilers that rescue stuck documents.
#
# CELERY_QUEUES overrides the MAIN worker's queues. While the maintenance
# process is dedicated (default) "maintenance" is removed from that list so
# it is not consumed twice. CELERY_DEDICATED_MAINTENANCE=0 runs a single
# worker consuming CELERY_QUEUES (default: all four queues), the old layout.
#
# CELERY_CONCURRENCY: recommended 2 (prefork; soft time limits require
# prefork). Keep >= 2 and size memory first: each child loads the parser/OCR
# stack.
MAIN_DEFAULT="document_ingestion,document_analysis,document_parsing"
ALL_DEFAULT="document_ingestion,document_analysis,maintenance,document_parsing"
DEDICATED="${CELERY_DEDICATED_MAINTENANCE:-1}"
LOG_LEVEL="${CELERY_LOG_LEVEL:-warning}"
APP="src.core.tasks.celery_entrypoint.celery_app"

if [ "$DEDICATED" = "0" ]; then
  echo "[run_worker.sh] Starting single Celery worker (dedicated maintenance disabled)..."
  exec celery -A "$APP" worker \
    --loglevel="$LOG_LEVEL" \
    --concurrency="${CELERY_CONCURRENCY:-2}" \
    --queues="${CELERY_QUEUES:-$ALL_DEFAULT}" \
    --hostname="main@%h" \
    --without-gossip \
    --without-mingle
fi

MAIN_QUEUES="${CELERY_QUEUES:-$MAIN_DEFAULT}"
# Drop "maintenance" from the main list (the dedicated process owns it).
MAIN_QUEUES="$(echo "$MAIN_QUEUES" | tr ',' '\n' | grep -vx 'maintenance' | paste -sd, -)"
MAIN_QUEUES="${MAIN_QUEUES:-$MAIN_DEFAULT}"

echo "[run_worker.sh] Starting Celery workers: main=[$MAIN_QUEUES] maintenance=[maintenance]..."
celery -A "$APP" worker \
  --loglevel="$LOG_LEVEL" \
  --concurrency="${CELERY_CONCURRENCY:-2}" \
  --queues="$MAIN_QUEUES" \
  --hostname="main@%h" \
  --without-gossip \
  --without-mingle &
MAIN_PID=$!

celery -A "$APP" worker \
  --loglevel="$LOG_LEVEL" \
  --concurrency="${CELERY_MAINTENANCE_CONCURRENCY:-1}" \
  --queues="maintenance" \
  --hostname="maintenance@%h" \
  --without-gossip \
  --without-mingle &
MAINT_PID=$!

# Forward termination to both so Celery does a warm shutdown.
trap 'kill -TERM "$MAIN_PID" "$MAINT_PID" 2>/dev/null || true' TERM INT

# If either process exits, stop the other and exit non-zero so the platform
# restarts the whole container (a half-alive worker would silently stall).
set +e
wait -n "$MAIN_PID" "$MAINT_PID"
STATUS=$?
set -e
echo "[run_worker.sh] A Celery worker exited (status $STATUS); stopping the other."
kill -TERM "$MAIN_PID" "$MAINT_PID" 2>/dev/null || true
wait "$MAIN_PID" "$MAINT_PID" 2>/dev/null || true
exit $(( STATUS == 0 ? 1 : STATUS ))
