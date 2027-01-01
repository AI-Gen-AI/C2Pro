"""Los nodos de coherencia abren la sesión con el tenant puesto y degradan con aviso.

`clause_embeddings` y `projects` tienen RLS: una sesión sin `app.current_tenant`
no ve el proyecto, así que la lectura devolvía "no hay vectores" (o un
`PermissionError`) en vez de los vectores que hay. Estas pruebas fijan las dos
cosas que no pueden volver a romperse sin que se note en CI:

- la sesión se abre con `get_session_with_tenant(tenant)`, no con el
  `_session_factory()` a pelo;
- un error de base de datos degrada con aviso, no revienta la evaluación.

La prueba contra PostgreSQL real, con un rol NOSUPERUSER NOBYPASSRLS, está en
`tests/integration/coherence/test_coherence_nodes_tenant_rls_pg.py`.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError

from src.coherence.graph import nodes
from src.coherence.graph.state import (
    ClauseWithEmbedding,
    CoherenceGraphState,
    EvaluationConfig,
)
from src.coherence.models import Clause
from src.core import database as core_database

TENANT = UUID("c30fe672-6654-4382-b7a4-e51cfc49c1b0")
PROJECT = UUID("82e70d8a-9b76-4741-b207-543876aaaf8c")


def _state(*, clauses: int = 1) -> CoherenceGraphState:
    built = [Clause(id=f"clause-{i}", text="texto sintético") for i in range(clauses)]
    return CoherenceGraphState(
        project_id=str(PROJECT),
        clauses=built,
        # `rag_similarity_check_async` sale antes de tocar la base si el estado no
        # trae cláusulas enriquecidas: sin esto el nodo no llega al camino que
        # degrada y la prueba no probaría lo que dice probar.
        enriched_clauses=[ClauseWithEmbedding(clause=c) for c in built],
        config=EvaluationConfig(tenant_id=str(TENANT), include_rag_similarity=True),
    )


class _Repository:
    """Doble del repositorio: registra con qué tenant se construyó."""

    instances: list[_Repository] = []
    embeddings: dict[str, list[float]] = {"clause-0": [0.1, 0.2]}
    error: Exception | None = None

    def __init__(self, session: Any, tenant_id: Any = None) -> None:
        self.session = session
        self.tenant_id = tenant_id
        _Repository.instances.append(self)

    async def load_embeddings_batch(self, **_kwargs: Any) -> dict[str, list[float]]:
        if _Repository.error is not None:
            raise _Repository.error
        return dict(_Repository.embeddings)

    async def find_cross_document_pairs(self, **_kwargs: Any) -> list[Any]:
        if _Repository.error is not None:
            raise _Repository.error
        return []


@pytest.fixture(autouse=True)
def _clean() -> Any:
    _Repository.instances = []
    _Repository.embeddings = {"clause-0": [0.1, 0.2]}
    _Repository.error = None
    yield
    _Repository.instances = []
    _Repository.error = None


@pytest.fixture
def sessions(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Sustituye la fábrica por una que apunta los tenants que se le piden."""

    seen: list[Any] = []

    @asynccontextmanager
    async def fake_session(tenant_id: Any) -> Any:
        seen.append(tenant_id)
        yield object()

    monkeypatch.setattr(core_database, "_session_factory", object())
    monkeypatch.setattr(core_database, "get_session_with_tenant", fake_session)
    from src.coherence.adapters.persistence import pgvector_embedding_repository as module

    monkeypatch.setattr(module, "PgvectorEmbeddingRepository", _Repository)
    return seen


@pytest.mark.asyncio
async def test_context_embeddings_open_the_session_with_the_tenant(sessions: list[Any]) -> None:
    embeddings = await nodes._fetch_context_embeddings(_state())

    assert embeddings == {"clause-0": [0.1, 0.2]}
    assert sessions == [TENANT], "la sesión tiene que abrirse con app.current_tenant puesto"
    assert _Repository.instances[0].tenant_id == TENANT


@pytest.mark.asyncio
async def test_rag_pairs_open_the_session_with_the_tenant(sessions: list[Any]) -> None:
    pairs = await nodes._load_rag_similarity_pairs(_state())

    assert pairs == []
    assert sessions == [TENANT], "la lectura de pares RAG también necesita el tenant"
    assert _Repository.instances[0].tenant_id == TENANT


@pytest.mark.asyncio
async def test_a_database_error_degrades_instead_of_raising(sessions: list[Any]) -> None:
    _Repository.error = SQLAlchemyError("connection reset by peer")

    embeddings, errors = await nodes._load_context_embeddings(_state())

    assert embeddings == {}
    assert len(errors) == 1
    assert errors[0].startswith("Embedding load failed:")


@pytest.mark.asyncio
async def test_the_rag_node_degrades_on_a_permission_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def denied(_state: CoherenceGraphState) -> list[Any]:
        raise PermissionError("Cannot search embeddings for project outside tenant")

    monkeypatch.setattr(nodes, "_load_rag_similarity_pairs", denied)

    outcome = await nodes.rag_similarity_check_async(_state())

    assert outcome["cross_pairs"] == []
    assert outcome["errors"] == [
        "RAG similarity denied: Cannot search embeddings for project outside tenant"
    ]


@pytest.mark.asyncio
async def test_the_rag_node_degrades_on_a_database_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(_state: CoherenceGraphState) -> list[Any]:
        raise SQLAlchemyError("server closed the connection unexpectedly")

    monkeypatch.setattr(nodes, "_load_rag_similarity_pairs", broken)

    outcome = await nodes.rag_similarity_check_async(_state())

    assert outcome["cross_pairs"] == []
    assert len(outcome["errors"]) == 1
    assert outcome["errors"][0].startswith("RAG similarity failed:")


@pytest.mark.asyncio
async def test_no_tenant_skips_the_read_without_touching_the_database(
    sessions: list[Any],
) -> None:
    state = CoherenceGraphState(
        project_id=str(PROJECT),
        clauses=[Clause(id="clause-0", text="texto sintético")],
        config=EvaluationConfig(tenant_id=None, include_rag_similarity=True),
    )

    embeddings, errors = await nodes._load_context_embeddings(state)

    assert embeddings == {}
    assert errors == ["Embedding load denied: Vector search requires tenant context"]
    assert sessions == [], "sin tenant no se abre sesión"
