"""JV1-A3 follow-up: the maintenance queue must not starve behind long tasks.

Two layers:
- saturation experiment on a REAL Celery app with the in-memory broker and the
  threads pool (a subprocess: unit runs replace ``celery`` with a stub). Main
  worker slots are both busy with long tasks; a maintenance task must still run
  when it has its own worker, and (control) starves when all queues share one.
- ``scripts/run_worker.sh`` is executed with a fake ``celery`` binary to prove
  the two-process layout, queue split, env overrides and supervision.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "run_worker.sh"

_EXPERIMENT = r'''
import json, threading
from contextlib import ExitStack
from celery import Celery
from celery.contrib.testing.worker import start_worker
from celery.exceptions import TimeoutError as CeleryTimeoutError

def build():
    app = Celery("sat", broker="memory://", backend="cache+memory://", set_as_current=False)
    app.conf.task_routes = {"slow": {"queue": "document_ingestion"}, "reconcile": {"queue": "maintenance"}}
    app.conf.task_default_queue = "document_analysis"
    release = threading.Event()
    started = [threading.Event() for _ in range(2)]
    # Each app needs its own task closures. By default @app.task also registers
    # a finalizer for future apps, which can reuse the previous release event.
    @app.task(name="slow", shared=False)
    def slow(slot):
        started[slot].set()
        release.wait()
        return "done"
    @app.task(name="reconcile", shared=False)
    def reconcile():
        return "reconciled"
    return app, started, release

def run(dedicated: bool):
    app, started, release = build()
    out = {}
    ctxs = []
    if dedicated:
        ctxs.append(start_worker(app, pool="threads", concurrency=2, perform_ping_check=False, queues="document_ingestion,document_analysis,document_parsing", hostname="main@x", loglevel="ERROR"))
        ctxs.append(start_worker(app, pool="threads", concurrency=1, perform_ping_check=False, queues="maintenance", hostname="maintenance@x", loglevel="ERROR"))
    else:
        ctxs.append(start_worker(app, pool="threads", concurrency=2, perform_ping_check=False, queues="document_ingestion,document_analysis,maintenance,document_parsing", hostname="main@x", loglevel="ERROR"))
    with ExitStack() as stack:
        for ctx in ctxs:
            stack.enter_context(ctx)
        try:
            for slot in range(2):
                app.send_task("slow", args=[slot])
            for slot, signal in enumerate(started):
                if not signal.wait(10):
                    raise AssertionError(f"{dedicated=}: slow task {slot} did not occupy a slot")
            r = app.send_task("reconcile")
            try:
                out["reconcile"] = r.get(timeout=5)
            except CeleryTimeoutError:
                out["reconcile"] = "TimeoutError"
        finally:
            release.set()
        if not dedicated:
            out["after_release"] = r.get(timeout=5)
    return out

print(json.dumps({"dedicated": run(True), "shared": run(False)}))
'''


def test_dedicated_maintenance_worker_runs_while_main_slots_are_saturated() -> None:
    pytest.importorskip("celery")
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", _EXPERIMENT],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    outcome = json.loads(proc.stdout.strip().splitlines()[-1])
    # Dedicated maintenance process: the reconciler runs within its schedule.
    assert outcome["dedicated"]["reconcile"] == "reconciled"
    # Control: with one shared pool of 2 the same load starves it (the finding).
    assert outcome["shared"]["reconcile"] == "TimeoutError"
    assert outcome["shared"]["after_release"] == "reconciled"


@pytest.fixture
def fake_celery(tmp_path: Path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "celery.log"
    (bindir / "celery").write_text(
        textwrap.dedent(
            f"""\
            #!/bin/bash
            echo "$*" >> {log}
            case "$*" in
              *maintenance@*) [ -n "${{FAKE_MAINT_EXIT:-}}" ] && {{ sleep 1; exit 3; }} ;;
            esac
            exec sleep 60
            """
        )
    )
    (bindir / "python").write_text("#!/bin/bash\nexit 0\n")
    for name in ("celery", "python"):
        (bindir / name).chmod(0o755)
    return bindir, log


def _env(bindir: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CELERY_")}
    env["PATH"] = f"{bindir}:{env['PATH']}"
    env.update(extra)
    return env


def _launch(bindir: Path, **extra: str) -> subprocess.Popen[str]:
    return subprocess.Popen(  # noqa: S603
        ["bash", str(SCRIPT)],
        env=_env(bindir, **extra),
        cwd=SCRIPT.parent.parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_for_lines(log: Path, count: int) -> list[str]:
    deadline = time.time() + 10
    while time.time() < deadline:
        lines = log.read_text().splitlines() if log.exists() else []
        if len(lines) >= count:
            return lines
        time.sleep(0.1)
    raise AssertionError(f"expected {count} celery launches, saw {log.read_text() if log.exists() else ''}")


def _stop(proc: subprocess.Popen[str]) -> int:
    proc.send_signal(signal.SIGTERM)
    return proc.wait(timeout=10)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
def test_script_starts_main_and_dedicated_maintenance_workers(fake_celery) -> None:
    bindir, log = fake_celery
    proc = _launch(bindir)
    try:
        lines = _wait_for_lines(log, 2)
    finally:
        _stop(proc)
    main = next(line for line in lines if "main@%h" in line)
    maint = next(line for line in lines if "maintenance@%h" in line)
    assert "--queues=document_ingestion,document_analysis,document_parsing" in main
    assert "maintenance" not in main.split("--queues=")[1].split(" ")[0]
    assert "--concurrency=2" in main
    assert "--queues=maintenance" in maint
    assert "--concurrency=1" in maint
    for line in (main, maint):
        assert "-A src.core.tasks.celery_entrypoint.celery_app worker" in line
        assert "-P" not in line.split()  # prefork stays the default pool


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
def test_script_honours_env_and_strips_maintenance_from_explicit_queues(fake_celery) -> None:
    bindir, log = fake_celery
    proc = _launch(
        bindir,
        CELERY_QUEUES="document_ingestion,maintenance",
        CELERY_CONCURRENCY="3",
        CELERY_MAINTENANCE_CONCURRENCY="2",
    )
    try:
        lines = _wait_for_lines(log, 2)
    finally:
        _stop(proc)
    main = next(line for line in lines if "main@%h" in line)
    maint = next(line for line in lines if "maintenance@%h" in line)
    assert "--queues=document_ingestion " in main
    assert "--concurrency=3" in main
    assert "--concurrency=2" in maint


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
def test_script_can_disable_the_dedicated_maintenance_process(fake_celery) -> None:
    bindir, log = fake_celery
    proc = _launch(bindir, CELERY_DEDICATED_MAINTENANCE="0", CELERY_QUEUES="document_parsing,maintenance")
    try:
        lines = _wait_for_lines(log, 1)
        time.sleep(0.5)
        assert len(log.read_text().splitlines()) == 1
    finally:
        _stop(proc)
    assert "--queues=document_parsing,maintenance" in lines[0]


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
def test_container_exits_when_either_worker_dies(fake_celery) -> None:
    """Railway restarts the container only if the script exits."""
    bindir, log = fake_celery
    proc = _launch(bindir, FAKE_MAINT_EXIT="1")
    try:
        code = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    assert code == 3
    time.sleep(0.5)
    left = subprocess.run(  # noqa: S603
        ["pgrep", "-f", f"{bindir}/celery"], capture_output=True, text=True, check=False
    )
    assert left.stdout.strip() == ""  # the surviving main worker was stopped too


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
def test_script_forwards_sigterm_to_both_workers(fake_celery) -> None:
    bindir, log = fake_celery
    proc = _launch(bindir)
    _wait_for_lines(log, 2)
    _stop(proc)  # the exit code is not the contract; no orphaned workers is
    time.sleep(0.5)
    left = subprocess.run(["pgrep", "-f", "sleep 60"], capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert left.stdout.strip() == ""
