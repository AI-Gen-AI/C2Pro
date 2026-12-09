"""
Cloudflare R2 implementation of the IStorageService port.

Refers to Suite ID: TS-UAD-PER-R2-001.

Protected by circuit breaker to prevent cascading failures
when R2/S3 storage is unavailable.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO, Protocol, TypeVar, cast
from uuid import UUID

import structlog
from anyio import AsyncFile, CancelScope, NamedTemporaryFile, to_thread

from src.config import settings
from src.core.exceptions import StorageError
from src.core.resilience import (
    CircuitBreakerConfig,
    CircuitBreakerOpenError,
    CircuitBreakerRegistry,
)
from src.core.resilience.circuit_breaker import CircuitBreaker
from src.core.resilience.config import get_circuit_breaker_settings
from src.documents.domain.storage_keys import is_document_object_prefix
from src.documents.ports.storage_service import IStorageService

logger = structlog.get_logger()


_T = TypeVar("_T")


async def _finish_io(task: asyncio.Task[_T]) -> _T:
    """Retain ownership of in-flight I/O through repeated cancellation."""
    with CancelScope(shield=True):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
    return task.result()


async def _owned_io(
    operation: Coroutine[Any, Any, _T],
    discard: Callable[[_T], Coroutine[Any, Any, None]] | None = None,
) -> _T:
    """Do not abandon a thread operation or its late-acquired resource."""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with CancelScope(shield=True):
            try:
                result = await _finish_io(task)
                if discard is not None:
                    await _finish_io(asyncio.create_task(discard(result)))
            except (Exception, asyncio.CancelledError) as exc:
                logger.warning("r2_cancelled_io_cleanup_failed", error_type=type(exc).__name__)
        raise


async def _discard_temporary_file(tmp: AsyncFile[bytes]) -> None:
    try:
        await tmp.aclose()
    finally:
        Path(cast(str, tmp.name)).unlink(missing_ok=True)


class _R2Client(Protocol):
    async def put_object(self, **kwargs: Any) -> Any: ...
    async def get_object(self, **kwargs: Any) -> Any: ...
    async def delete_object(self, **kwargs: Any) -> Any: ...
    async def list_objects_v2(self, **kwargs: Any) -> Any: ...
    async def delete_objects(self, **kwargs: Any) -> Any: ...


class R2StorageService(IStorageService):
    """
    R2 Storage Service with circuit breaker protection.

    Refers to Suite ID: TS-UAD-PER-R2-001.
    """

    download_object_is_temporary = True  # every download is a NamedTemporaryFile(delete=False)

    def __init__(self, client: _R2Client) -> None:
        self._client = client
        self._bucket = settings.r2_bucket_name
        self._endpoint = settings.storage_endpoint.rstrip("/")
        self._circuit_breaker = self._init_circuit_breaker()

    def _init_circuit_breaker(self) -> CircuitBreaker | None:
        """Initialize circuit breaker for R2 operations."""
        cb_settings = get_circuit_breaker_settings()
        if not cb_settings.enable_circuit_breakers:
            return None

        return CircuitBreakerRegistry.register(
            CircuitBreakerConfig(
                service_name="r2_storage",
                failure_threshold=cb_settings.r2_failure_threshold,
                recovery_timeout=cb_settings.r2_recovery_timeout,
            )
        )

    async def _check_circuit_breaker(self) -> None:
        """Check circuit breaker state before operation."""
        if self._circuit_breaker and not await self._circuit_breaker.can_execute():
            raise StorageError("R2 storage circuit breaker is open")

    async def upload_file(self, file_content: BinaryIO, file_id: UUID, file_extension: str) -> str:
        key = f"{file_id}{file_extension}"
        await self._check_circuit_breaker()

        try:
            body = await self._read_content(file_content)
            await self._client.put_object(Bucket=self._bucket, Key=key, Body=body)
            if self._circuit_breaker:
                await self._circuit_breaker.record_success()
            logger.debug("r2_upload_success", key=key, bucket=self._bucket)
            return f"{self._endpoint}/{self._bucket}/{key}"
        except CircuitBreakerOpenError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            if self._circuit_breaker:
                await self._circuit_breaker.record_failure(exc)
            logger.warning("r2_upload_failed", key=key, error=str(exc))
            raise StorageError(str(exc)) from exc

    async def download_file(self, file_name_in_storage: str) -> Path:
        return await self._download_key(Path(file_name_in_storage).name)

    async def download_object(self, key: str) -> Path:
        """Download an immutable object by its exact key (never reduced to a basename)."""
        if not key or key != key.strip() or key.startswith("/") or ".." in key.split("/"):
            raise StorageError("Invalid immutable storage key")
        return await self._download_key(key)

    async def delete_prefix(self, prefix: str) -> None:
        """Delete every object of one document, paging through the bucket listing."""
        if not is_document_object_prefix(prefix):
            raise StorageError("delete_prefix requires a single document prefix")
        await self._check_circuit_breaker()

        try:
            deleted = 0
            continuation: str | None = None
            while True:
                request: dict[str, Any] = {"Bucket": self._bucket, "Prefix": prefix}
                if continuation:
                    request["ContinuationToken"] = continuation
                page = await self._client.list_objects_v2(**request)
                keys = [
                    str(item["Key"])
                    for item in page.get("Contents", [])
                    if str(item.get("Key", "")).startswith(prefix)
                ]
                if keys:
                    result = await self._client.delete_objects(
                        Bucket=self._bucket,
                        Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
                    )
                    if isinstance(result, dict) and result.get("Errors"):
                        raise StorageError(f"{len(result['Errors'])} objects under {prefix} were not deleted")
                    deleted += len(keys)
                if not page.get("IsTruncated"):
                    break
                continuation = page.get("NextContinuationToken")
            if self._circuit_breaker:
                await self._circuit_breaker.record_success()
            logger.debug("r2_prefix_delete_success", prefix=prefix, deleted=deleted)
        except CircuitBreakerOpenError:
            raise
        except Exception as exc:
            if self._circuit_breaker:
                await self._circuit_breaker.record_failure(exc)
            logger.warning("r2_prefix_delete_failed", prefix=prefix, error=str(exc))
            raise StorageError(str(exc)) from exc

    @staticmethod
    async def _close_download_body(body: Any) -> None:
        close = getattr(body, "close", None)
        if callable(close):
            with CancelScope(shield=True):
                if inspect.iscoroutinefunction(close):
                    await _owned_io(close())
                else:
                    await _owned_io(to_thread.run_sync(close))

    @staticmethod
    async def _copy_download_body(body: Any, suffix: str) -> Path:
        read = getattr(body, "read", None)
        if not callable(read):
            raise StorageError("R2 response body is not readable")
        manager = NamedTemporaryFile(delete=False, suffix=suffix)
        tmp = await _owned_io(manager.__aenter__(), _discard_temporary_file)
        temporary_path = Path(cast(str, tmp.name))
        try:
            try:
                while True:
                    if inspect.iscoroutinefunction(read):
                        chunk = await read(1024 * 1024)
                    else:
                        # Finish a pending synchronous read before closing its body.
                        chunk = await _owned_io(to_thread.run_sync(read, 1024 * 1024))
                    if not chunk:
                        break
                    await _owned_io(tmp.write(chunk))
            finally:
                with CancelScope(shield=True):
                    await _owned_io(tmp.aclose())
            return temporary_path
        except BaseException:
            with suppress(OSError):
                temporary_path.unlink(missing_ok=True)
            raise

    async def _download_key(self, key: str) -> Path:
        await self._check_circuit_breaker()
        temporary_path: Path | None = None
        complete = False
        try:
            response = await self._client.get_object(Bucket=self._bucket, Key=key)
            body = response.get("Body")
            try:
                if body is None:
                    raise StorageError("R2 response has no body")
                temporary_path = await self._copy_download_body(body, Path(key).suffix)
            finally:
                await self._close_download_body(body)
            if self._circuit_breaker:
                await self._circuit_breaker.record_success()
            logger.debug("r2_download_success", key=key)
            complete = True
            return temporary_path
        except CircuitBreakerOpenError:
            raise
        except Exception as exc:
            if self._circuit_breaker:
                await self._circuit_breaker.record_failure(exc)
            logger.warning("r2_download_failed", key=key, error=str(exc))
            raise StorageError(str(exc)) from exc
        finally:
            if not complete and temporary_path is not None:
                with suppress(OSError):
                    temporary_path.unlink(missing_ok=True)

    async def delete_file(self, file_name_in_storage: str) -> None:
        key = Path(file_name_in_storage).name
        await self._check_circuit_breaker()

        try:
            await self._client.delete_object(Bucket=self._bucket, Key=key)
            if self._circuit_breaker:
                await self._circuit_breaker.record_success()
            logger.debug("r2_delete_success", key=key)
        except CircuitBreakerOpenError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            if self._circuit_breaker:
                await self._circuit_breaker.record_failure(exc)
            logger.warning("r2_delete_failed", key=key, error=str(exc))
            raise StorageError(str(exc)) from exc

    async def get_file_path(self, file_name_in_storage: str) -> Path:
        """Return a local temporary path for a remotely stored object."""
        return await self.download_file(file_name_in_storage)

    async def file_exists(self, key: str) -> bool:
        """Check whether a file exists in the R2 bucket by its object key."""
        await self._check_circuit_breaker()
        try:
            await self._client.get_object(Bucket=self._bucket, Key=key)
            return True
        except Exception:
            return False

    async def upload_bytes(self, data: bytes, key: str) -> str:
        """Upload raw bytes to R2 under a content-addressed key."""
        await self._check_circuit_breaker()
        try:
            await self._client.put_object(Bucket=self._bucket, Key=key, Body=data)
            if self._circuit_breaker:
                await self._circuit_breaker.record_success()
            logger.debug("r2_upload_bytes_success", key=key, bucket=self._bucket)
            return f"{self._endpoint}/{self._bucket}/{key}"
        except CircuitBreakerOpenError:
            raise
        except Exception as exc:
            if self._circuit_breaker:
                await self._circuit_breaker.record_failure(exc)
            logger.warning("r2_upload_bytes_failed", key=key, error=str(exc))
            raise StorageError(str(exc)) from exc

    async def _read_content(self, file_content: BinaryIO) -> bytes:
        read_method = file_content.read
        if inspect.iscoroutinefunction(read_method):
            return cast(bytes, await read_method())
        return read_method()
