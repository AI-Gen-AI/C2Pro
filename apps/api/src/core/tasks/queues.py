"""Celery queue topology and per-queue time limits.

Why this exists: a single ``document_parsing`` queue carried parse/OCR, the
N1-N17 analysis graph AND the beat reconcilers. A long parse starved the
reconcilers that exist to rescue stuck documents, and nothing bounded how long
a task could run, so a hung task held its slot (and its document in
PARSING) forever.

Topology (names are the wire contract; do not rename without a drain plan):

- ``document_ingestion``: parse / OCR / chunk (``process_document_async``).
- ``document_analysis``: N4 etc. and other long, LLM-bound work.
- ``maintenance``: beat reconcilers, snapshots, HITL reconcile. Short and
  cheap; it must never wait behind a parse.
- ``document_parsing``: LEGACY. Nothing is published to it any more, but the
  default worker still consumes it so messages enqueued by the previous
  release (or by a pod still on the old image during a rolling deploy) drain
  instead of being orphaned.

Soft limits raise ``SoftTimeLimitExceeded`` inside the task (prefork pool only;
it is a signal) so it can record a user-visible failure. Hard limits kill the
child process; the stale-processing reconciler then rescues whatever the dead
task left behind. The broker ``visibility_timeout`` must exceed the longest
hard limit, otherwise Redis redelivers a message that is still being worked on
(late-ack tasks would then run twice).
"""

from __future__ import annotations

import os
import warnings
from dataclasses import dataclass

QUEUE_INGESTION = "document_ingestion"
QUEUE_ANALYSIS = "document_analysis"
QUEUE_MAINTENANCE = "maintenance"
QUEUE_LEGACY = "document_parsing"

#: Queues the default worker consumes (also the ``CELERY_QUEUES`` default in
#: ``scripts/run_worker.sh``). One single-worker pilot keeps working unchanged.
DEFAULT_WORKER_QUEUES: tuple[str, ...] = (
    QUEUE_INGESTION,
    QUEUE_ANALYSIS,
    QUEUE_MAINTENANCE,
    QUEUE_LEGACY,
)

# Seconds. Soft < hard so the task gets a window to record its failure.
_DEFAULT_LIMITS: dict[str, tuple[int, int]] = {
    QUEUE_INGESTION: (1500, 1800),
    QUEUE_ANALYSIS: (1200, 1500),
    QUEUE_MAINTENANCE: (120, 180),
}
_ENV_PREFIX: dict[str, str] = {
    QUEUE_INGESTION: "CELERY_INGESTION",
    QUEUE_ANALYSIS: "CELERY_ANALYSIS",
    QUEUE_MAINTENANCE: "CELERY_MAINTENANCE",
}

DEFAULT_VISIBILITY_TIMEOUT = 2100
#: Minimum gap between the longest hard limit and the visibility timeout.
VISIBILITY_MARGIN_SECONDS = 60


@dataclass(frozen=True)
class TimeLimits:
    soft: int
    hard: int


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        warnings.warn(f"{name}={raw!r} is not an integer; using {default}", stacklevel=2)
        return default
    if value <= 0:
        warnings.warn(f"{name}={value} must be positive; using {default}", stacklevel=2)
        return default
    return value


def resolve_time_limits(queue: str) -> TimeLimits:
    """Soft/hard limits for a queue, env-overridable.

    ``CELERY_<INGESTION|ANALYSIS|MAINTENANCE>_SOFT_TIME_LIMIT`` and
    ``CELERY_<...>_TIME_LIMIT`` (hard). A soft limit that is not strictly below
    the hard limit would leave no window to record the failure, so the soft
    limit is clamped below it.
    """
    default_soft, default_hard = _DEFAULT_LIMITS[queue]
    prefix = _ENV_PREFIX[queue]
    soft = _env_int(f"{prefix}_SOFT_TIME_LIMIT", default_soft)
    hard = _env_int(f"{prefix}_TIME_LIMIT", default_hard)
    if soft >= hard:
        clamped = max(1, hard - 30) if hard > 30 else max(1, hard - 1)
        warnings.warn(
            f"{prefix}_SOFT_TIME_LIMIT ({soft}) must be below {prefix}_TIME_LIMIT "
            f"({hard}); using soft={clamped}",
            stacklevel=2,
        )
        soft = clamped
    return TimeLimits(soft=soft, hard=hard)


INGESTION_LIMITS = resolve_time_limits(QUEUE_INGESTION)
ANALYSIS_LIMITS = resolve_time_limits(QUEUE_ANALYSIS)
MAINTENANCE_LIMITS = resolve_time_limits(QUEUE_MAINTENANCE)


def resolve_visibility_timeout(longest_hard_limit: int) -> int:
    """Broker visibility timeout, never below the longest hard limit + margin."""
    configured = _env_int("CELERY_VISIBILITY_TIMEOUT", DEFAULT_VISIBILITY_TIMEOUT)
    floor = longest_hard_limit + VISIBILITY_MARGIN_SECONDS
    if configured < floor:
        warnings.warn(
            f"CELERY_VISIBILITY_TIMEOUT ({configured}) must exceed the longest hard "
            f"time limit ({longest_hard_limit}); using {floor}",
            stacklevel=2,
        )
        return floor
    return configured


VISIBILITY_TIMEOUT = resolve_visibility_timeout(
    max(INGESTION_LIMITS.hard, ANALYSIS_LIMITS.hard, MAINTENANCE_LIMITS.hard)
)

# Explicit task -> queue map. Tasks that name their queue in the decorator
# (ingestion/analysis) are listed too so there is one reviewable table.
TASK_QUEUES: dict[str, str] = {
    # ingestion
    "src.core.tasks.ingestion_tasks.process_document_async": QUEUE_INGESTION,
    # analysis (long, LLM/graph bound)
    "documents.analyze_document": QUEUE_ANALYSIS,
    "documents.analyze_document_n4_only_pilot": QUEUE_ANALYSIS,
    "project_graph.run": QUEUE_ANALYSIS,
    "coherence.evaluate_approved_revision": QUEUE_ANALYSIS,
    "materialization.materialize_trusted_artifact": QUEUE_ANALYSIS,
    "temporal.recompute_legacy_changes": QUEUE_ANALYSIS,
    # maintenance (beat reconcilers, snapshots, HITL reconcile)
    "handle_failed_task": QUEUE_MAINTENANCE,
    "budget_alerts.run": QUEUE_MAINTENANCE,
    "alerts.reevaluate_deadlines": QUEUE_MAINTENANCE,
    "project_snapshots.enqueue_daily": QUEUE_MAINTENANCE,
    "project_snapshots.write": QUEUE_MAINTENANCE,
    "project_snapshots.retention": QUEUE_MAINTENANCE,
    "hitl_resume.reconcile": QUEUE_MAINTENANCE,
    "hitl_resume.reconcile_health_projection": QUEUE_MAINTENANCE,
    "documents.reconcile_stale_processing": QUEUE_MAINTENANCE,
    "project_graph.reconcile_trusted_projections": QUEUE_MAINTENANCE,
    "project_graph.reevaluate_exhausted": QUEUE_MAINTENANCE,
    "materialization.reconcile_pending": QUEUE_MAINTENANCE,
    "ops.heartbeat": QUEUE_MAINTENANCE,
    "ops.provision_n4_budget_period": QUEUE_MAINTENANCE,
}

_LIMITS_BY_QUEUE: dict[str, TimeLimits] = {
    QUEUE_INGESTION: INGESTION_LIMITS,
    QUEUE_ANALYSIS: ANALYSIS_LIMITS,
    QUEUE_MAINTENANCE: MAINTENANCE_LIMITS,
}


def build_task_routes() -> dict[str, dict[str, str]]:
    return {name: {"queue": queue} for name, queue in TASK_QUEUES.items()}


def build_task_annotations() -> dict[str, dict[str, int]]:
    """Per-task ``soft_time_limit`` / ``time_limit`` derived from the queue."""
    return {
        name: {
            "soft_time_limit": _LIMITS_BY_QUEUE[queue].soft,
            "time_limit": _LIMITS_BY_QUEUE[queue].hard,
        }
        for name, queue in TASK_QUEUES.items()
    }
