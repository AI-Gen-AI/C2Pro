"""
C2Pro - 500 con cabeceras CORS.

Una excepción no controlada no puede dejar al navegador sin respuesta legible. En Starlette el
handler de ``Exception`` se instala en ``ServerErrorMiddleware``, que va **por fuera** del
``CORSMiddleware``: el 500 sale sin ``Access-Control-Allow-Origin`` y el navegador lo convierte en
``net::ERR_FAILED``. El comprador ve «Failed to fetch» en vez del error, y en una subida el
documento puede haber quedado guardado: reintenta y duplica.

Este middleware va **por dentro** del ``CORSMiddleware`` (se registra justo antes que él), captura
la excepción y responde el 500 con el formato de error de la API. Como la respuesta sale por el
camino normal, el ``CORSMiddleware`` le añade sus cabeceras.

Evidencia de por qué hace falta: un 500 de una ruta, con ``CORSMiddleware`` delante, responde
``access-control-allow-origin: (ausente)``; el mismo 500 respondido por este middleware lo lleva.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger()

ErrorHandler = Callable[[Request, Exception], Awaitable[Any]]


class UnhandledErrorMiddleware:
    """Convierte una excepción no controlada en el 500 de la API, dentro del CORSMiddleware."""

    def __init__(self, app: ASGIApp, handler: ErrorHandler | None = None) -> None:
        self.app = app
        self._handler = handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_tracking_start(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_tracking_start)
        except Exception as exc:  # noqa: BLE001 - es la red de seguridad del servidor
            if response_started:
                # La respuesta ya había empezado: no se puede reescribir el estado.
                raise
            response = await self._build_response(scope, exc)
            await response(scope, receive, send)

    async def _build_response(self, scope: Scope, exc: Exception) -> JSONResponse:
        handler = self._handler
        if handler is None:
            # Import perezoso: el módulo de handlers importa la configuración de la aplicación.
            from src.core.handlers import general_exception_handler

            handler = general_exception_handler

        try:
            return await handler(Request(scope), exc)
        except Exception:  # noqa: BLE001 - el handler nunca puede tumbar la respuesta
            logger.error(
                "unhandled_error_handler_failed",
                path=str(scope.get("path", "")),
                error_type=type(exc).__name__,
                error_message=str(exc),
                exc_info=True,
            )
            return JSONResponse(
                {
                    "status_code": 500,
                    "code": "INTERNAL_ERROR",
                    "error_code": "INTERNAL_ERROR",
                    "message": "Error interno del servidor.",
                    "path": str(scope.get("path", "")),
                },
                status_code=500,
            )
