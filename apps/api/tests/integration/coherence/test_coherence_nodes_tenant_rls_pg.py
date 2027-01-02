"""Los dos nodos de coherencia contra PostgreSQL real, con RLS y un rol sin privilegios.

`clause_embeddings`, `clauses`, `documents` y `projects` llevan RLS por tenant.
Una sesión sin `app.current_tenant` no ve el proyecto: la lectura de vectores
devolvía cero y la de pares RAG lanzaba `PermissionError`. El fallo es invisible
desde fuera (parece que no hay datos), así que se comprueba con el rol de verdad:

- un rol `NOSUPERUSER NOBYPASSRLS` (dueño y superusuario se saltan RLS y no
  probarían nada),
- los dos nodos abriendo la sesión con `get_session_with_tenant`,
- y el mismo repositorio con una sesión sin tenant, que no puede ver nada.

Requiere `C2PRO_N4_SCRATCH_DSN` apuntando a una base `*_test` migrada con
Alembic, igual que el resto de pruebas `*_pg` de este repositorio.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.coherence.adapters.persistence.pgvector_embedding_repository import (
    PgvectorEmbeddingRepository,
)
from src.coherence.graph import nodes
from src.coherence.graph.state import (
    ClauseWithEmbedding,
    CoherenceGraphState,
    EvaluationConfig,
)
from src.coherence.models import Clause
from src.core import database as core_database

_DSN = os.environ.get("C2PRO_N4_SCRATCH_DSN", "")
_PROBE_ROLE = "coherence_rls_probe"
#: Se genera en cada ejecución: no hay ninguna contraseña escrita en el repositorio.
_PROBE_PASSWORD = uuid4().hex

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires isolated migrated *_test database (C2PRO_N4_SCRATCH_DSN)"),
]


def _probe_dsn() -> str:
    """El mismo destino, autenticado como el rol sin privilegios."""

    parsed = urlparse(_DSN)
    netloc = f"{_PROBE_ROLE}:{_PROBE_PASSWORD}@{parsed.hostname}"
    if parsed.port:
        netloc += f":{parsed.port}"
    # El motor asíncrono necesita el driver explícito en el esquema.
    return urlunparse(parsed._replace(scheme="postgresql+asyncpg", netloc=netloc))


async def _owner_connection() -> asyncpg.Connection:
    return await asyncpg.connect(_DSN)


async def _seed(tenant: UUID, project: UUID, clause_id: str) -> None:
    conn = await _owner_connection()
    try:
        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        await conn.execute(
            """
            INSERT INTO public.tenants (id, name, slug, subscription_plan)
            VALUES ($1, 'coherence rls tenant', $2, 'free')
            """,
            tenant,
            f"coherence-rls-{tenant.hex}",
        )
        await conn.execute(
            """
            INSERT INTO public.projects (id, tenant_id, name, project_type, status)
            VALUES ($1, $2, 'coherence rls project', 'construction', 'active')
            """,
            project,
            tenant,
        )
        await conn.execute(
            """
            INSERT INTO public.clause_embeddings
                (tenant_id, clause_id, project_id, document_type, embedding)
            VALUES ($1, $2, $3, 'contract',
                    (array_fill(0.1::real, ARRAY[1536]))::vector)
            """,
            tenant,
            clause_id,
            project,
        )
    finally:
        await conn.close()


async def _cleanup(tenant: UUID, project: UUID) -> None:
    conn = await _owner_connection()
    try:
        await conn.execute("SELECT set_config('app.current_tenant', $1, false)", str(tenant))
        await conn.execute("DELETE FROM public.clause_embeddings WHERE project_id = $1", project)
        await conn.execute("DELETE FROM public.projects WHERE id = $1", project)
        await conn.execute("DELETE FROM public.tenants WHERE id = $1", tenant)
    finally:
        await conn.close()


async def _create_probe_role() -> None:
    """Un rol de verdad: sin superusuario y sin BYPASSRLS."""

    conn = await _owner_connection()
    try:
        await conn.execute(
            f"""
            DO $do$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_PROBE_ROLE}') THEN
                    CREATE ROLE {_PROBE_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS;
                END IF;
            END $do$
            """
        )
        # La contraseña cambia en cada ejecución: se fija siempre, no solo al crear.
        await conn.execute(f"ALTER ROLE {_PROBE_ROLE} PASSWORD '{_PROBE_PASSWORD}'")
        await conn.execute(f"GRANT USAGE ON SCHEMA public TO {_PROBE_ROLE}")
        await conn.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {_PROBE_ROLE}")
    finally:
        await conn.close()


def _state(tenant: UUID, project: UUID, clause_id: str) -> CoherenceGraphState:
    clause = Clause(id=clause_id, text="texto sintético del contrato")
    return CoherenceGraphState(
        project_id=str(project),
        clauses=[clause],
        # Sin cláusulas enriquecidas `rag_similarity_check_async` sale antes de
        # consultar la base y la prueba no ejercitaría la consulta RAG.
        enriched_clauses=[
            ClauseWithEmbedding(clause=clause, embedding=[0.1] * 1536, document_type="contract")
        ],
        config=EvaluationConfig(tenant_id=str(tenant), include_rag_similarity=True),
    )


async def test_the_nodes_see_the_project_only_because_the_session_carries_the_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant, project, clause_id = uuid4(), uuid4(), f"clause-{uuid4().hex[:12]}"
    await _create_probe_role()
    await _seed(tenant, project, clause_id)
    engine = create_async_engine(_probe_dsn(), pool_pre_ping=True)
    monkeypatch.setattr(
        core_database, "_session_factory", async_sessionmaker(engine, expire_on_commit=False)
    )
    try:
        state = _state(tenant, project, clause_id)

        embeddings, errors = await nodes._load_context_embeddings(state)
        assert errors == [], errors
        assert clause_id in embeddings, "el nodo tiene que ver el vector que hay"

        rag = await nodes.rag_similarity_check_async(state)
        assert rag["errors"] == [], rag["errors"]

        # El control: la misma lectura sin tenant en la sesión no ve el proyecto.
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            repo = PgvectorEmbeddingRepository(session, tenant_id=nodes._vector_tenant(tenant))
            with pytest.raises(PermissionError):
                await repo.load_embeddings_batch(clause_ids=[clause_id], project_id=project)
    finally:
        await engine.dispose()
        await _cleanup(tenant, project)
