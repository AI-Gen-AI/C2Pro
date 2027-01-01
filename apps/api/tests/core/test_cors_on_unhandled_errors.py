"""
Un 500 tiene que llegar al navegador con sus cabeceras CORS.

El defecto que se cubre: con ``CORSMiddleware`` delante, un 500 de una ruta salía **sin**
``Access-Control-Allow-Origin`` (el handler de ``Exception`` vive en ``ServerErrorMiddleware``, por
fuera de CORS). El navegador convierte ese 500 en ``net::ERR_FAILED`` y el comprador ve «Failed to
fetch» en vez del error; en una subida, además, el documento puede haber quedado guardado.

Con ``UnhandledErrorMiddleware`` por dentro de CORS, el 500 sale por el camino normal y lleva sus
cabeceras.
"""

import asyncio
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import Message, Receive, Scope, Send

from src.core.middleware.unhandled_errors import UnhandledErrorMiddleware

ORIGIN = "http://localhost:3100"
OTHER_ORIGIN = "http://localhost:3000"


async def _stub_handler(_request: Any, exc: Exception) -> JSONResponse:
    """Mismo formato que el handler general de la API, sin arrastrar la configuración."""
    return JSONResponse(
        {
            "status_code": 500,
            "code": "INTERNAL_ERROR",
            "error_code": "INTERNAL_ERROR",
            "message": "Error interno del servidor.",
            "reference_id": "ref-de-prueba",
            "path": "/boom",
            "error_type": type(exc).__name__,
        },
        status_code=500,
    )


def _build_app(*, with_middleware: bool, allow_origin: str = ORIGIN) -> FastAPI:
    app = FastAPI()

    @app.post("/boom")
    async def boom() -> JSONResponse:  # pragma: no cover - siempre lanza
        raise RuntimeError("explotó el endpoint")

    @app.post("/ok")
    async def ok() -> JSONResponse:
        return JSONResponse({"id": "doc-1"}, status_code=202)

    if with_middleware:
        app.add_middleware(UnhandledErrorMiddleware, handler=_stub_handler)

    # CORS se registra al final: en Starlette el último middleware añadido es el más externo.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[allow_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


def test_un_500_lleva_las_cabeceras_cors_del_origen_permitido() -> None:
    client = TestClient(_build_app(with_middleware=True), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_el_500_conserva_el_formato_de_error_de_la_api() -> None:
    client = TestClient(_build_app(with_middleware=True), raise_server_exceptions=False)

    body = client.post("/boom", headers={"Origin": ORIGIN}).json()

    assert body["status_code"] == 500
    assert body["error_code"] == "INTERNAL_ERROR"
    assert body["path"] == "/boom"
    assert body["error_type"] == "RuntimeError"


def test_sin_el_middleware_el_500_sale_sin_cors_que_es_el_defecto() -> None:
    """Documenta el defecto: así se comporta hoy un 500 sin este middleware."""
    client = TestClient(_build_app(with_middleware=False), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") is None


def test_un_origen_no_permitido_sigue_sin_cabecera() -> None:
    client = TestClient(_build_app(with_middleware=True), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": OTHER_ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") is None


def test_una_respuesta_correcta_no_se_toca() -> None:
    client = TestClient(_build_app(with_middleware=True), raise_server_exceptions=False)

    response = client.post("/ok", headers={"Origin": ORIGIN})

    assert response.status_code == 202
    assert response.headers.get("access-control-allow-origin") == ORIGIN
    assert response.json() == {"id": "doc-1"}


# ────────────────────────────────────────────────────────────────────────────────────────────────
# Composición real: el handler de producción, y excepciones que no vienen de la ruta.
# ────────────────────────────────────────────────────────────────────────────────────────────────


async def _receive() -> dict[str, Any]:  # pragma: no cover - el middleware no lee del cuerpo
    return {"type": "http.request", "body": b"", "more_body": False}


class _ExplotaDentro(BaseHTTPMiddleware):
    """Como TenantIsolationMiddleware: revienta por dentro de CORS y por fuera de la ruta."""

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        if request.headers.get("x-explota-middleware"):
            raise RuntimeError("explotó el middleware")
        return await call_next(request)


def _build_real_app(*, handler: Any = None) -> FastAPI:
    app = FastAPI()

    @app.post("/boom")
    async def boom() -> JSONResponse:  # pragma: no cover - siempre lanza
        raise RuntimeError("explotó el endpoint")

    @app.post("/ok")
    async def ok() -> JSONResponse:
        return JSONResponse({"id": "doc-1"}, status_code=202)

    app.add_middleware(_ExplotaDentro)
    app.add_middleware(UnhandledErrorMiddleware, **({"handler": handler} if handler else {}))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[ORIGIN],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


def test_con_el_handler_de_produccion_el_500_lleva_cors_y_el_formato_real() -> None:
    # Sin handler propio: el middleware usa `general_exception_handler`, el de la aplicación.
    client = TestClient(_build_real_app(), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN
    body = response.json()
    assert body["status_code"] == 500
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert body["path"] == "/boom"
    # El identificador de referencia llega al cliente; el stack trace no se pierde, va al log.
    assert body["details"]["reference_id"]


def test_una_excepcion_de_un_middleware_interno_tambien_lleva_cors() -> None:
    client = TestClient(_build_real_app(), raise_server_exceptions=False)

    response = client.post("/ok", headers={"Origin": ORIGIN, "x-explota-middleware": "1"})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN


def test_si_el_handler_falla_el_500_sigue_llevando_cors() -> None:
    async def handler_roto(_request: Any, _exc: Exception) -> JSONResponse:
        raise RuntimeError("el handler también explotó")

    client = TestClient(_build_real_app(handler=handler_roto), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN
    assert response.json()["error_code"] == "INTERNAL_ERROR"  # respuesta de respaldo del middleware


def test_si_la_respuesta_ya_empezo_la_excepcion_se_relanza() -> None:
    """No se puede reescribir una respuesta a medias: el middleware no la toca."""

    async def app_que_responde_y_revienta(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("tarde")

    middleware = UnhandledErrorMiddleware(app_que_responde_y_revienta, handler=_stub_handler)
    scope: Scope = {"type": "http", "method": "POST", "path": "/x", "headers": []}

    async def send(_message: Message) -> None:  # pragma: no cover - no debería llegar
        return None

    with pytest.raises(RuntimeError):
        asyncio.run(middleware(scope, _receive, send))


def test_la_aplicacion_real_lo_registra_dentro_del_cors() -> None:
    """Composición real: en la app de producción el middleware va por dentro de CORSMiddleware."""
    from src.main import create_application

    app = create_application()
    nombres = [middleware.cls.__name__ for middleware in app.user_middleware]

    assert "CORSMiddleware" in nombres
    assert "UnhandledErrorMiddleware" in nombres
    # En Starlette el primero de la lista es el más externo: CORS tiene que envolverlo.
    assert nombres.index("CORSMiddleware") < nombres.index("UnhandledErrorMiddleware")

def test_en_produccion_el_500_no_filtra_el_detalle_interno(monkeypatch: pytest.MonkeyPatch) -> None:
    """El contrato del 500 en producción: referencia para soporte, nada del error por dentro."""
    from types import SimpleNamespace

    from src.core import handlers

    monkeypatch.setattr(handlers, "settings", SimpleNamespace(is_production=True))
    client = TestClient(_build_real_app(), raise_server_exceptions=False)

    response = client.post("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN
    body = response.json()
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert body["details"]["reference_id"]
    # Ni mensaje del error, ni tipo, ni traza: sólo la referencia para soporte.
    assert "error_message" not in body["details"]
    assert "stack_trace_preview" not in body["details"]
    assert "error_type" not in body["details"]
    assert "explotó el endpoint" not in response.text
    assert "Traceback" not in response.text
