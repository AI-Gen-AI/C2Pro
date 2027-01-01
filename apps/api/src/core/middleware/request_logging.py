"""
C2Pro - Request Logging Middleware

Middleware para logging estructurado de todas las requests HTTP.
"""

import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, TypeAlias

import structlog
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from src.core.observability.request_telemetry import record_http_request

logger = structlog.get_logger()

if TYPE_CHECKING:
    RequestType: TypeAlias = Request[Any]
else:
    RequestType = Request


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Middleware para logging estructurado de todas las requests.
    """

    async def dispatch(
        self, request: RequestType, call_next: Callable[[RequestType], Awaitable[Response]]
    ) -> Response:
        # Generar request ID
        request_id = request.headers.get("X-Request-ID", str(time.time_ns()))
        request.state.request_id = request_id

        # Bind to logging context
        structlog.contextvars.bind_contextvars(request_id=request_id)

        # Log request start
        start_time = time.perf_counter()

        logger.info(
            "request_started",
            method=request.method,
            path=request.url.path,
            query=str(request.query_params) if request.query_params else None,
            client_ip=self._get_client_ip(request),
        )

        # Process request
        try:
            response = await call_next(request)
        except Exception as e:
            # Log exception
            duration_ms = (time.perf_counter() - start_time) * 1000
            logger.error(
                "request_failed",
                method=request.method,
                path=request.url.path,
                duration_ms=round(duration_ms, 2),
                error=str(e),
            )
            record_http_request(
                method=request.method,
                path=request.url.path,
                status_code=500,
                duration_ms=duration_ms,
            )
            raise

        # Log request completion
        duration_ms = (time.perf_counter() - start_time) * 1000

        log_method = logger.info if response.status_code < 400 else logger.warning
        log_method(
            "request_completed",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=round(duration_ms, 2),
        )
        # Feed the rolling window the pilot's ops alerts read. Never raises.
        record_http_request(
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )

        # Add request ID to response headers
        response.headers["X-Request-ID"] = request_id
        # TS-E2E-PER-LRG-001: expose server-side processing duration.
        response.headers["Server-Timing"] = f"app;dur={round(duration_ms, 2)}"

        return response

    def _get_client_ip(self, request: RequestType) -> str:
        """Obtiene IP del cliente, considerando proxies."""
        # Check common proxy headers
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()

        real_ip = request.headers.get("X-Real-IP")
        if real_ip:
            return real_ip

        # Fallback to direct connection
        if request.client:
            return request.client.host

        return "unknown"
