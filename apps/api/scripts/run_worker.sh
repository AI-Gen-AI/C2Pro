#!/bin/bash
set -euo pipefail

echo "[run_worker.sh] Waiting for database schema readiness..."
python scripts/wait_for_schema.py
# Queues (see src/core/tasks/queues.py): document_ingestion, document_analysis,
# maintenance, plus the legacy document_parsing so messages from the previous
# release drain. One worker consumes all of them by default; to isolate load,
# run extra services with a narrower CELERY_QUEUES (e.g. maintenance only).
#
# CELERY_CONCURRENCY: recommended 2 for the single-worker pilot (prefork; also
# the soft time limits require prefork). Keep >= 2 so a long parse never
# blocks the maintenance reconcilers; raise it only after sizing memory (each
# child loads the parsers/OCR stack).
echo "[run_worker.sh] Starting Celery worker..."
exec celery -A src.core.tasks.celery_entrypoint.celery_app worker \
  --loglevel="${CELERY_LOG_LEVEL:-warning}" \
  --concurrency="${CELERY_CONCURRENCY:-2}" \
  --queues="${CELERY_QUEUES:-document_ingestion,document_analysis,maintenance,document_parsing}" \
  --without-gossip \
  --without-mingle
