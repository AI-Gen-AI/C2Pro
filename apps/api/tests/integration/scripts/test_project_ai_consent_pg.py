"""Punto 3 (c) contra PostgreSQL desechable: el comando y el trigger, de verdad.

Comprueba lo que una prueba con sesión falsa no puede: que la asignación queda registrada, que el
evento de concesión lo acepta el trigger append-only con su secuencia y su actor, y que un actor
sin asignación sigue siendo rechazado por la base (no solo por el comando).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    ProjectAiGrantDenied,
)
from tests.integration.analysis.test_n4_window_runner_pg import _prepare

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("C2PRO_N4_SCRATCH_DSN"),
        reason="requires disposable migrated PostgreSQL (C2PRO_N4_SCRATCH_DSN)",
    ),
]

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "project_ai_consent.py"
_spec = importlib.util.spec_from_file_location("project_ai_consent", _SCRIPT)
assert _spec is not None and _spec.loader is not None
consent = importlib.util.module_from_spec(_spec)
# Registered before execution: a dataclass under `from __future__ import annotations` resolves its
# annotations through sys.modules, and without this the collection fails with AttributeError.
sys.modules[_spec.name] = consent
_spec.loader.exec_module(consent)


def _args(tenant, project, actor, **overrides):
    import argparse

    base = {
        "tenant_id": str(tenant),
        "project_id": str(project),
        "actor_id": str(actor),
        "authorization_ref": None,
        "register_authorization": False,
        "evidence_locator": None,
        "verified_by": None,
        "valid_from": None,
        "valid_until": None,
        "assign_admin": False,
        "no_grant": False,
        "show": False,
        "dry_run": False,
        "confirm": True,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


@asynccontextmanager
async def _tenant_session(engine, tenant):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        await session.execute(
            text("SELECT set_config('app.current_tenant', :id, true)"), {"id": str(tenant)}
        )
        yield session


async def _actor_for(session, tenant) -> object:
    actor = await session.scalar(
        text("SELECT id FROM public.users WHERE tenant_id = :tenant LIMIT 1"), {"tenant": tenant}
    )
    if actor is None:
        actor = uuid4()
        await session.execute(
            text("INSERT INTO public.users (id, tenant_id, email, role) VALUES (:id,:t,:e,'user')"),
            {"id": actor, "t": tenant, "e": f"{actor}@example.test"},
        )
    return actor


async def test_the_command_registers_the_authorization_assigns_the_admin_and_grants() -> None:
    authority, project, engine = await _prepare()
    tenant = authority.tenant_id

    async with _tenant_session(engine, tenant) as session:
        actor = await _actor_for(session, tenant)

    plan = consent.build_plan(
        _args(
            tenant,
            project,
            actor,
            register_authorization=True,
            evidence_locator="fixture://dpa-2026-014",
            verified_by="synthetic-operator",
            valid_from="2026-01-01T00:00:00+00:00",
            valid_until="2027-12-01T00:00:00+00:00",
            assign_admin=True,
        )
    )

    async with _tenant_session(engine, tenant) as session:
        summary = await consent.apply_plan(session, plan)

    assert summary["steps"] == [
        "register_customer_authorization",
        "assign_project_ai_admin",
        "grant_project_ai_consent",
    ]

    async with _tenant_session(engine, tenant) as session:
        state = await consent.describe_state(session, tenant, project)
        admin = await session.scalar(
            text(
                "SELECT 1 FROM public.project_ai_admin_assignments "
                "WHERE tenant_id=:t AND project_id=:p AND user_id=:u"
            ),
            {"t": tenant, "p": project, "u": actor},
        )
        event = (
            await session.execute(
                text(
                    "SELECT kind, project_sequence, actor_id, customer_authorization_ref "
                    "FROM public.project_ai_authorization_events "
                    "WHERE tenant_id=:t AND project_id=:p ORDER BY project_sequence DESC LIMIT 1"
                ),
                {"t": tenant, "p": project},
            )
        ).first()

    assert admin is not None
    assert event is not None
    assert event[0] == "grant"
    assert event[1] == 1
    assert str(event[2]) == str(actor)
    assert str(event[3]) == str(plan.authorization_ref)
    assert state["last_decision"]["kind"] == "grant"
    assert state["assigned_admins"] == 1
    assert state["authorizations"][0]["currently_valid"] is True

    await engine.dispose()


async def test_the_database_still_refuses_a_grant_from_an_unassigned_actor() -> None:
    """El comando comprueba antes de escribir, pero la última palabra la tiene el trigger."""
    authority, project, engine = await _prepare()
    tenant = authority.tenant_id

    async with _tenant_session(engine, tenant) as session:
        actor = await _actor_for(session, tenant)
        reference = uuid4()
        await session.execute(
            text(
                """
                INSERT INTO public.project_ai_customer_authorizations
                    (tenant_id,project_id,id,evidence_locator,verified_by,valid_from,valid_until)
                VALUES (:t,:p,:id,'fixture://dpa','synthetic-operator',
                        clock_timestamp() - interval '1 day', clock_timestamp() + interval '30 days')
                """
            ),
            {"t": tenant, "p": project, "id": reference},
        )

    with pytest.raises(ProjectAiGrantDenied):
        async with _tenant_session(engine, tenant) as session:
            await ProjectAiAuthorization(session).record(
                tenant=tenant, project=project, actor=actor, customer_authorization_ref=reference
            )

    async with _tenant_session(engine, tenant) as session:
        events = await session.scalar(
            text(
                "SELECT count(*) FROM public.project_ai_authorization_events "
                "WHERE tenant_id=:t AND project_id=:p"
            ),
            {"t": tenant, "p": project},
        )
    assert events == 0

    await engine.dispose()
