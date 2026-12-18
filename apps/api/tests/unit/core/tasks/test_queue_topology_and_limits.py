"""JV1-A3: queue topology, per-queue time limits and broker visibility timeout."""
from __future__ import annotations

import re
import warnings
from pathlib import Path

import pytest

from src.core.tasks import queues
from src.core.tasks.celery_app import celery_app
from src.core.tasks.queues import (
    ANALYSIS_LIMITS,
    DEFAULT_WORKER_QUEUES,
    INGESTION_LIMITS,
    MAINTENANCE_LIMITS,
    QUEUE_ANALYSIS,
    QUEUE_INGESTION,
    QUEUE_LEGACY,
    QUEUE_MAINTENANCE,
    TASK_QUEUES,
    VISIBILITY_TIMEOUT,
    build_task_annotations,
    build_task_routes,
    resolve_time_limits,
    resolve_visibility_timeout,
)

TASKS_DIR = Path(__file__).resolve().parents[4] / "src" / "core" / "tasks"
_LIMIT_ENV = (
    "CELERY_INGESTION_SOFT_TIME_LIMIT",
    "CELERY_INGESTION_TIME_LIMIT",
    "CELERY_ANALYSIS_SOFT_TIME_LIMIT",
    "CELERY_ANALYSIS_TIME_LIMIT",
    "CELERY_MAINTENANCE_SOFT_TIME_LIMIT",
    "CELERY_MAINTENANCE_TIME_LIMIT",
    "CELERY_VISIBILITY_TIMEOUT",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _LIMIT_ENV:
        monkeypatch.delenv(name, raising=False)


def test_default_limits_match_the_agreed_budget() -> None:
    assert (resolve_time_limits(QUEUE_INGESTION).soft, resolve_time_limits(QUEUE_INGESTION).hard) == (1500, 1800)
    assert (resolve_time_limits(QUEUE_ANALYSIS).soft, resolve_time_limits(QUEUE_ANALYSIS).hard) == (1200, 1500)
    assert (resolve_time_limits(QUEUE_MAINTENANCE).soft, resolve_time_limits(QUEUE_MAINTENANCE).hard) == (120, 180)
    assert INGESTION_LIMITS.soft < INGESTION_LIMITS.hard
    assert ANALYSIS_LIMITS.soft < ANALYSIS_LIMITS.hard
    assert MAINTENANCE_LIMITS.soft < MAINTENANCE_LIMITS.hard


def test_limits_are_configurable_by_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CELERY_ANALYSIS_SOFT_TIME_LIMIT", "600")
    monkeypatch.setenv("CELERY_ANALYSIS_TIME_LIMIT", "900")
    limits = resolve_time_limits(QUEUE_ANALYSIS)
    assert (limits.soft, limits.hard) == (600, 900)


def test_soft_limit_is_clamped_below_hard_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A soft limit >= hard would leave no window to record the failure."""
    monkeypatch.setenv("CELERY_INGESTION_SOFT_TIME_LIMIT", "2000")
    monkeypatch.setenv("CELERY_INGESTION_TIME_LIMIT", "1000")
    with pytest.warns(UserWarning, match="must be below"):
        limits = resolve_time_limits(QUEUE_INGESTION)
    assert limits.soft < limits.hard == 1000


@pytest.mark.parametrize("bad", ["abc", "0", "-5"])
def test_invalid_limit_env_falls_back_to_default(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("CELERY_MAINTENANCE_TIME_LIMIT", bad)
    with pytest.warns(UserWarning):
        limits = resolve_time_limits(QUEUE_MAINTENANCE)
    assert limits.hard == 180


def test_visibility_timeout_defaults_above_the_longest_hard_limit() -> None:
    assert resolve_visibility_timeout(1800) == 2100
    assert max(
        INGESTION_LIMITS.hard, ANALYSIS_LIMITS.hard, MAINTENANCE_LIMITS.hard
    ) < VISIBILITY_TIMEOUT
    assert celery_app.conf.broker_transport_options == {"visibility_timeout": VISIBILITY_TIMEOUT}


def test_visibility_timeout_never_drops_below_hard_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Below the hard limit Redis would redeliver a message still being worked on."""
    monkeypatch.setenv("CELERY_VISIBILITY_TIMEOUT", "1000")
    with pytest.warns(UserWarning, match="must exceed"):
        assert resolve_visibility_timeout(1800) == 1800 + queues.VISIBILITY_MARGIN_SECONDS


def test_visibility_timeout_env_above_floor_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CELERY_VISIBILITY_TIMEOUT", "5000")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert resolve_visibility_timeout(1800) == 5000


def test_routing_separates_ingestion_analysis_and_maintenance() -> None:
    routes = build_task_routes()
    assert routes["src.core.tasks.ingestion_tasks.process_document_async"] == {"queue": QUEUE_INGESTION}
    assert routes["documents.analyze_document"] == {"queue": QUEUE_ANALYSIS}
    assert routes["documents.analyze_document_n4_only_pilot"] == {"queue": QUEUE_ANALYSIS}
    for task in (
        "documents.reconcile_stale_processing",
        "hitl_resume.reconcile",
        "hitl_resume.reconcile_health_projection",
        "project_graph.reconcile_trusted_projections",
        "materialization.reconcile_pending",
        "project_snapshots.enqueue_daily",
        "project_snapshots.write",
        "project_snapshots.retention",
        "budget_alerts.run",
    ):
        assert routes[task] == {"queue": QUEUE_MAINTENANCE}, task
    assert celery_app.conf.task_routes == routes


def test_every_beat_entry_runs_on_the_maintenance_queue() -> None:
    """A reconciler must never queue behind a parse/OCR or an analysis."""
    for key, entry in celery_app.conf.beat_schedule.items():
        assert TASK_QUEUES[entry["task"]] == QUEUE_MAINTENANCE, key


def test_every_named_task_is_routed() -> None:
    """A new @celery_app.task must be added to TASK_QUEUES (and so get limits)."""
    named: set[str] = set()
    for path in TASKS_DIR.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for block in re.findall(r"@celery_app\.task\((.*?)\)\s*\n(?:async )?def ", source, re.S):
            match = re.search(r'name="([^"]+)"', block)
            if match:
                named.add(match.group(1))
    assert named, "scan found no named tasks; the regex is stale"
    assert named - set(TASK_QUEUES) == set(), "tasks without an explicit queue/limit"


def test_annotations_give_each_queue_its_limits() -> None:
    annotations = build_task_annotations()
    assert annotations["documents.reconcile_stale_processing"] == {
        "soft_time_limit": MAINTENANCE_LIMITS.soft,
        "time_limit": MAINTENANCE_LIMITS.hard,
    }
    assert annotations["documents.analyze_document"] == {
        "soft_time_limit": ANALYSIS_LIMITS.soft,
        "time_limit": ANALYSIS_LIMITS.hard,
    }
    assert celery_app.conf.task_annotations == annotations
    for name, limits in annotations.items():
        assert limits["soft_time_limit"] < limits["time_limit"], name


def test_default_worker_consumes_all_queues_including_legacy_drain() -> None:
    assert set(DEFAULT_WORKER_QUEUES) == {
        QUEUE_INGESTION,
        QUEUE_ANALYSIS,
        QUEUE_MAINTENANCE,
        QUEUE_LEGACY,
    }
    worker = (TASKS_DIR.parents[2] / "scripts" / "run_worker.sh").read_text(encoding="utf-8")
    assert 'ALL_DEFAULT="' + ",".join(DEFAULT_WORKER_QUEUES) + '"' in worker
    assert "CELERY_CONCURRENCY:-2" in worker
    assert "CELERY_MAINTENANCE_CONCURRENCY:-1" in worker


def test_document_tasks_declare_queue_limits_and_no_auto_retry_on_timeout() -> None:
    """The celery stub in unit runs ignores decorator kwargs; assert them on source."""
    source = (TASKS_DIR / "ingestion_tasks.py").read_text(encoding="utf-8")
    assert "queue=QUEUE_INGESTION" in source
    assert "soft_time_limit=INGESTION_LIMITS.soft" in source
    assert "time_limit=INGESTION_LIMITS.hard" in source
    assert source.count("queue=QUEUE_ANALYSIS") == 2
    assert source.count("soft_time_limit=ANALYSIS_LIMITS.soft") == 2
    assert source.count("dont_autoretry_for") == 2
