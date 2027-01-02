"""Regression: private verified downloads are bounded and temporary copies owned."""
from __future__ import annotations

import asyncio
import hashlib
import tempfile
import threading
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from anyio import NamedTemporaryFile

from src.core.exceptions import StorageError
from src.documents.adapters.http.router import _OwnedDownloadResponse
from src.documents.adapters.storage import factory, r2_storage_service
from src.documents.application.document_source import RevisionSourceError, fetch_source_file

CHUNK = 1024 * 1024


class _BoundedBody:
    def __init__(self, total: int, fail_after: int | None = None):
        self.remaining = total
        self.reads = []
        self.closed = False
        self.fail_after = fail_after

    def read(self, size: int) -> bytes:
        assert 0 < size <= CHUNK
        if self.fail_after is not None and len(self.reads) >= self.fail_after:
            raise OSError("synthetic read failure")
        self.reads.append(size)
        size = min(size, self.remaining)
        self.remaining -= size
        return b"x" * size

    def close(self):
        self.closed = True


@pytest.fixture
def service_and_body(monkeypatch, tmp_path):
    def make(body):
        client = SimpleNamespace(get_object=lambda **kwargs: {"Body": body})
        monkeypatch.setattr(
            r2_storage_service, "get_circuit_breaker_settings",
            lambda: SimpleNamespace(enable_circuit_breakers=False),
        )
        monkeypatch.setattr(
            r2_storage_service, "NamedTemporaryFile",
            partial(NamedTemporaryFile, dir=tmp_path),
        )
        return r2_storage_service.R2StorageService(factory._AsyncBoto3S3Client(client))
    return make


@pytest.mark.asyncio
async def test_real_factory_adapter_reads_in_bounded_chunks(service_and_body, tmp_path):
    body = _BoundedBody(38 * CHUNK + 123)
    service = service_and_body(body)
    path = await service.download_object("revision.pdf")
    try:
        assert path.stat().st_size == 38 * CHUNK + 123
        assert len(body.reads) == 40
        assert body.closed
    finally:
        path.unlink()
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_storage_failure_closes_body_and_removes_partial_copy(service_and_body, tmp_path):
    body = _BoundedBody(5 * CHUNK, fail_after=2)
    service = service_and_body(body)
    with pytest.raises(StorageError):
        await service.download_object("revision.pdf")
    assert body.closed
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_cancelled_download_removes_partial_copy(monkeypatch, tmp_path):
    class Body:
        closed = False
        started = asyncio.Event()
        async def read(self, size):
            self.started.set()
            await asyncio.Event().wait()
        async def close(self):
            self.closed = True
    body = Body()
    monkeypatch.setattr(r2_storage_service, "get_circuit_breaker_settings",
                        lambda: SimpleNamespace(enable_circuit_breakers=False))
    monkeypatch.setattr(r2_storage_service, "NamedTemporaryFile",
                        partial(NamedTemporaryFile, dir=tmp_path))
    client = SimpleNamespace(get_object=AsyncMock(return_value={"Body": body}))
    service = r2_storage_service.R2StorageService(client)
    task = asyncio.create_task(service.download_object("revision.pdf"))
    await asyncio.wait_for(body.started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert body.closed
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [True, False])
async def test_hash_failure_cleans_owned_copy_only(tmp_path, owned):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"synthetic mismatched bytes")
    storage = SimpleNamespace(download_object_is_temporary=owned,
                              download_object=AsyncMock(return_value=path))
    revision = SimpleNamespace(blob_key="revision.pdf",
                               blob_hash=hashlib.sha256(b"expected").hexdigest())
    with pytest.raises(RevisionSourceError):
        await fetch_source_file(storage=storage, document=SimpleNamespace(), revision=revision)
    assert path.exists() is not owned


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", [False, True])
async def test_response_cleanup_on_success_or_interrupted_send(tmp_path, interrupt):
    path = tmp_path / "temporary.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic")
    response = _OwnedDownloadResponse(path)
    sent = []
    async def receive():
        # Never report a disconnect: Starlette races the body against a disconnect
        # listener, and an instant disconnect wins on Python 3.12's scheduler.
        await asyncio.Event().wait()
    async def send(message):
        assert message["type"] != "http.response.pathsend"
        assert path.exists()
        if interrupt and message["type"] == "http.response.body":
            # A client that goes away surfaces as an OSError from send(). A raw
            # CancelledError is swallowed by anyio's task group on Python 3.12,
            # which made this test depend on the interpreter, not on cleanup.
            raise OSError("client disconnected")
        sent.append(message)
    scope = {"type": "http", "method": "GET", "headers": [],
             "asgi": {"version": "3.0", "spec_version": "2.4"},
             "extensions": {"http.response.pathsend": {}}}
    if interrupt:
        with pytest.raises((OSError, BaseExceptionGroup)):
            await response(scope, receive, send)
    else:
        await response(scope, receive, send)
        assert any(m.get("body") == b"%PDF-1.4 synthetic" for m in sent)
    assert not path.exists()

@pytest.mark.asyncio
async def test_cancelled_sync_get_closes_late_response_body():
    started = threading.Event()
    release = threading.Event()
    body = _BoundedBody(CHUNK)

    def get(**kwargs):
        started.set()
        if not release.wait(5):
            raise TimeoutError("synthetic blocked get")
        return {"Body": body}

    client = factory._AsyncBoto3S3Client(SimpleNamespace(get_object=get))
    task = asyncio.create_task(client.get_object())
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert body.closed


@pytest.mark.asyncio
async def test_cancel_during_temp_creation_removes_late_file(monkeypatch, tmp_path):
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    original = tempfile.NamedTemporaryFile

    def blocked_create(*args, **kwargs):
        kwargs["dir"] = tmp_path
        tmp = original(*args, **kwargs)
        started.set()
        try:
            if not release.wait(5):
                tmp.close()
                raise TimeoutError("synthetic blocked temporary creation")
            return tmp
        finally:
            finished.set()

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", blocked_create)
    body = SimpleNamespace(read=AsyncMock(return_value=b""))
    task = asyncio.create_task(r2_storage_service.R2StorageService._copy_download_body(body, ".pdf"))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert await asyncio.to_thread(finished.wait, 2)
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_cancelled_sync_read_finishes_before_body_close(service_and_body, tmp_path):
    class Body:
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        closed_event = threading.Event()
        closed = False
        closed_before_read_finished = False

        def read(self, size):
            self.started.set()
            if not self.release.wait(5):
                raise TimeoutError("synthetic blocked read")
            self.finished.set()
            return b"x" * size

        def close(self):
            self.closed_before_read_finished = not self.finished.is_set()
            self.closed = True
            self.closed_event.set()

    body = Body()
    service = service_and_body(body)
    task = asyncio.create_task(service.download_object("revision.pdf"))
    try:
        assert await asyncio.to_thread(body.started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        # Give an incorrectly concurrent close a chance to enter its thread.
        await asyncio.to_thread(body.closed_event.wait, 0.3)
    finally:
        body.release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert body.closed
    assert not body.closed_before_read_finished
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_response_cleanup_on_asgi_client_disconnect(tmp_path):
    pytest.importorskip("starlette", minversion="1.9.0")
    path = tmp_path / "disconnect.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic")
    response = _OwnedDownloadResponse(path)
    started = asyncio.Event()

    async def receive():
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        assert path.exists()
        assert message["type"] != "http.response.pathsend"
        started.set()
        await asyncio.Event().wait()

    scope = {"type": "http", "method": "GET", "headers": [],
             "asgi": {"version": "3.0", "spec_version": "2.3"},
             "extensions": {"http.response.pathsend": {}}}
    await asyncio.wait_for(response(scope, receive, send), timeout=3)
    assert started.is_set()
    assert not path.exists()
