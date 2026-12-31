"""
Un 500 tiene que llegar al navegador con sus cabeceras CORS.

El defecto que se cubre: con ``CORSMiddleware`` delante, un 500 de una ruta salía **sin**
``Access-Control-Allow-Origin`` (el handler de ``Exception`` vive en ``ServerErrorMiddleware``, por
fuera de CORS). El navegador convierte ese 500 en ``net::ERR_FAILED`` y el comprador ve «Failed to
fetch» en vez del error; en una subida, además, el documento puede haber quedado guardado.

Con ``UnhandledErrorMiddleware`` por dentro de CORS, el 500 sale por el camino normal y lleva sus
cabeceras.
"""

from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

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
