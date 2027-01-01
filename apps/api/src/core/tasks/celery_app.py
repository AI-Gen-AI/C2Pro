"""
C2Pro - Celery Application Factory

This module configures and exposes the Celery application instance.
It sets up Redis as the broker and result backend and configures task
auto-discovery.

This is the entry point for Celery workers.
Refers to Suite ID: TS-OPS-CELERY-QUEUE-001.
"""

import os

from celery import Celery

import src.analysis.adapters.ai.tools  # noqa: F401 - registers @register_tool classes for workers
from src.config import settings
from src.core.tasks.queues import (
    QUEUE_ANALYSIS,
    VISIBILITY_TIMEOUT,
    build_task_annotations,
    build_task_routes,
)
from src.core.tasks.redis_urls import (
    redis_ssl_options,
    resolve_broker_url,
    resolve_result_backend_url,
)

try:  # the test suite replaces `celery` with a stub module with no subpackages
    from celery.schedules import crontab as _crontab
except ImportError:  # pragma: no cover - only the isolated test SDK does this
    _crontab = None

# --- Celery Application Instance ---

# How to run a worker for this app:
# From project root: celery -A apps.api.src.core.tasks.celery_app.celery_app worker --loglevel=info -P gevent
# Inside Docker/apps/api: celery -A src.core.tasks.celery_app.celery_app worker --loglevel=info
#
# Soft time limits are signal based and only work on the default prefork pool.
# Do NOT pass -P gevent/eventlet/threads: the limits (and the user-visible
# timeout failure) would silently stop working. See queues.py for the topology.

# Celery uses a dedicated broker/result-backend Redis when CELERY_BROKER_URL /
# CELERY_RESULT_BACKEND_URL are set, otherwise falls back to the application
# redis_url. TLS is derived independently per URL: a rediss:// URL (e.g. Upstash)
# requires explicit ssl_cert_reqs or kombu raises at connection time and EVERY
# .delay() fails silently (document parsing, coherence, alerts, snapshots); a
# plaintext redis:// broker (e.g. a Railway Redis on private networking) uses no SSL.
_broker_url = resolve_broker_url(settings)
_backend_url = resolve_result_backend_url(settings)

celery_app = Celery(
    "c2pro_worker",
    broker=_broker_url,
    backend=_backend_url,
    include=[
        "src.analysis.adapters.ai.tools",
        "src.core.tasks.ingestion_tasks",
        "src.core.tasks.budget_alerts",
        "src.core.tasks.deadline_alerts",
        "src.core.tasks.project_graph_tasks",
        "src.core.tasks.approved_evaluation",
        "src.core.tasks.materialization_tasks",
        "src.core.tasks.ops_heartbeat",
        "src.core.tasks.temporal_tasks",
        "src.core.tasks.snapshot_tasks",
        "src.core.tasks.snapshot_retention",
        "src.core.tasks.hitl_resume_reconciler",
        "src.core.tasks.document_recovery",
        "src.core.tasks.n4_budget_provisioning",
    ],
)

# --- Configuration ---

celery_app.conf.update(
    # Broker settings. broker_connection_retry_on_startup keeps the worker alive,
    # retrying with kombu's incremental backoff when the broker is briefly
    # unreachable (it does not exit, so start.sh's 5s restart loop is not amplified
    # during an outage). The durable fix for the outage is the uncapped broker.
    broker_connection_retry_on_startup=True,
    # TLS derived independently per broker/backend URL (None = no SSL for redis://).
    broker_use_ssl=redis_ssl_options(_broker_url),
    redis_backend_use_ssl=redis_ssl_options(_backend_url),
    # Queue topology (see queues.py). Every task is routed explicitly; the
    # default only catches a future task nobody routed. Long work is the safe
    # default: a 120 s maintenance limit would kill an unrouted analysis task.
    task_default_queue=QUEUE_ANALYSIS,
    task_default_exchange=QUEUE_ANALYSIS,
    task_default_routing_key=QUEUE_ANALYSIS,
    task_routes=build_task_routes(),
    # Per-task soft/hard limits derived from the queue (env-overridable).
    task_annotations=build_task_annotations(),
    # Redis redelivers an unacked message after this long. It must exceed the
    # longest hard time limit or a running task would be delivered twice.
    broker_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT},
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=3600,  # Expire results after 1 hour
    task_track_started=True,
    # Worker settings
    worker_prefetch_multiplier=1,  # Ensures workers only take one task at a time (good for long-running tasks)
    # Beat schedule (periodic tasks)
    beat_schedule={
        "budget-alerts-every-10-mins": {
            "task": "budget_alerts.run",
            "schedule": 600.0,
        },
        "deadline-alerts-daily": {
            "task": "alerts.reevaluate_deadlines",
            "schedule": 86400.0,
        },
        "project-snapshots-daily": {
            "task": "project_snapshots.enqueue_daily",
            "schedule": 86400.0,
        },
        "project-snapshots-retention": {
            "task": "project_snapshots.retention",
            "schedule": 86400.0,
        },
        # A resume is driven by an HTTP request, so a worker that dies takes
        # the retry with it. This sweep is what makes crash recovery actually
        # happen; it is bounded per run and skips operations whose lease is
        # still being renewed.
        # One stamp a minute in the shared cache: /health/scheduler reads its age
        # and the pilot watchdog alerts when the scheduler service stops.
        "ops-heartbeat": {
            "task": "ops.heartbeat",
            "schedule": 60.0,
        },
        # The accounting month changes and every N4 analysis stops with
        # BUDGET_OR_RESERVATION_UNAVAILABLE until the new period has caps.
        # Carry the configured caps over; never invent one. Daily, so a missed
        # beat or a deploy on the 1st still provisions before the first run.
        # The accounting month changes and every N4 analysis stops with
        # BUDGET_OR_RESERVATION_UNAVAILABLE until the new period has caps.
        # Carry the configured caps over; never invent one. A crontab on the
        # first days of the month, not a 24 h interval: an interval restarts on
        # every deploy, so a deploy on the 1st could push the first run past the
        # first analysis of the month. Repeats on the 2nd and 3rd catch a missed
        # beat; the task is idempotent per period.
        "n4-budget-rollover-month-start": {
            "task": "ops.provision_n4_budget_period",
            "schedule": (
                _crontab(minute=15, hour=3, day_of_month="1,2,3")
                if _crontab is not None
                else 86400.0
            ),
        },
        "hitl-resume-reconcile": {
            "task": "hitl_resume.reconcile",
            "schedule": 60.0,
        },
        # #795: trusted HITL finalization writes a durable GRAPH_COMPLETED
        # Health projection obligation. This bounded sweep recovers a lost
        # post-commit Celery dispatch without replaying the graph or decision.
        "hitl-health-projection-reconcile": {
            "task": "hitl_resume.reconcile_health_projection",
            "schedule": 60.0,
        },
        "document-processing-reconcile": {
            "task": "documents.reconcile_stale_processing",
            "schedule": 60.0,
        },
        # #714: a trusted commit's ProjectGraph enqueue is best effort; the
        # durable obligation it leaves behind is re-dispatched from here.
        "project-graph-trusted-projection-reconcile": {
            "task": "project_graph.reconcile_trusted_projections",
            "schedule": 300.0,
        },
        # C3b-1: an approval's artifact-keyed materialization obligation is
        # normally fulfilled in the approval transaction itself; anything left
        # pending (lost dispatch, crash) is re-dispatched from here.
        "trusted-materialization-reconcile": {
            "task": "materialization.reconcile_pending",
            "schedule": 120.0,
        },
    },
)


# Opt-in PILOT scheduler scope. The default production schedule stays unchanged.
# A dedicated pilot Beat must not dispatch unrelated HITL, recovery, retention
# or budget jobs merely to test ProjectGraph durable re-enqueue (#714).
def select_beat_schedule(
    schedule: dict[str, dict[str, object]], *, project_graph_only: bool
) -> dict[str, dict[str, object]]:
    if not project_graph_only:
        return schedule
    key = "project-graph-trusted-projection-reconcile"
    if key not in schedule:
        raise RuntimeError("PROJECT_GRAPH_BEAT_ENTRY_MISSING")
    return {key: schedule[key]}


celery_app.conf.beat_schedule = select_beat_schedule(
    dict(celery_app.conf.beat_schedule),
    project_graph_only=os.getenv("C2PRO_BEAT_PROJECTGRAPH_ONLY", "").strip().lower()
    in {"1", "true", "yes"},
)


if __name__ == "__main__":
    celery_app.start()
