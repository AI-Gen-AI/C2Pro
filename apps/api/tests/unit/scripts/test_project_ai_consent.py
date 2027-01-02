"""Punto 3 (c): comando auditado de consentimiento de IA por proyecto.

Comprueba lo que el comando puede romper sin base de datos: que no escriba sin --confirm, que no
conceda con una autorizacion caducada o revocada, que no conceda si el actor no esta asignado, y
que el camino bueno registre autorizacion, asignacion y evento en ese orden.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import sys
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "project_ai_consent.py"
_spec = importlib.util.spec_from_file_location("project_ai_consent", _SCRIPT)
assert _spec is not None and _spec.loader is not None
consent = importlib.util.module_from_spec(_spec)
# Registered before execution: a dataclass under `from __future__ import annotations` resolves its
# annotations through sys.modules, and without this the collection fails with AttributeError.
sys.modules[_spec.name] = consent
_spec.loader.exec_module(consent)


def _args(**overrides: Any) -> argparse.Namespace:
    base = {
        "tenant_id": str(uuid4()),
        "project_id": str(uuid4()),
        "actor_id": str(uuid4()),
        "authorization_ref": None,
        "register_authorization": False,
        "evidence_locator": None,
        "verified_by": None,
        "operator": "g2-operador",
        "revoke": False,
        "reason": None,
        "valid_from": None,
        "valid_until": None,
        "assign_admin": False,
        "no_grant": False,
        "show": False,
        "dry_run": True,
        "confirm": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


NOW = datetime(2026, 12, 27, 18, 30, tzinfo=UTC)


class _Session:
    """Registra lo que el comando escribe y responde a las precondiciones."""

    def __init__(
        self,
        *,
        project: bool = True,
        authorization_valid: bool = False,
        admin: bool = False,
        tenant: Any = None,
    ):
        self.tenant = tenant
        self.project = project
        self.authorization_valid = authorization_valid
        self.admin = admin
        self.statements: list[str] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0

    async def scalar(self, statement: Any, params: Any = None) -> Any:
        sql = str(statement)
        if "current_setting" in sql:
            return str(self.tenant) if self.tenant is not None else None
        if "FROM public.projects" in sql:
            return 1 if self.project else None
        if "project_ai_customer_authorizations" in sql:
            return 1 if self.authorization_valid else None
        if "project_ai_admin_assignments" in sql:
            return 1 if self.admin else None
        return None

    async def execute(self, statement: Any, params: Any = None) -> Any:
        sql = str(statement)
        self.statements.append(sql)
        self.calls.append((sql, dict(params or {})))
        if "project_ai_admin_assignments" in sql and "INSERT" in sql:
            self.admin = True
        if "project_ai_customer_authorizations" in sql and "INSERT" in sql:
            self.authorization_valid = True
        return None

    async def commit(self) -> None:
        self.commits += 1

    def in_transaction(self) -> bool:
        return True

    async def rollback(self) -> None:  # pragma: no cover - por si el llamante lo usa
        return None


def test_a_grant_needs_either_a_registered_reference_or_the_registration_data() -> None:
    with pytest.raises(ValueError, match="authorization-ref"):
        consent.build_plan(_args(), now=NOW)


def test_registering_requires_evidence_and_a_validity_window() -> None:
    with pytest.raises(ValueError, match="evidence-locator"):
        consent.build_plan(_args(register_authorization=True, verified_by="ops"), now=NOW)

    with pytest.raises(ValueError, match="valid-from"):
        consent.build_plan(
            _args(register_authorization=True, evidence_locator="DPA-1", verified_by="ops"), now=NOW
        )


def test_a_window_that_is_already_over_or_not_started_is_refused() -> None:
    with pytest.raises(ValueError, match="past"):
        consent.build_plan(
            _args(
                register_authorization=True,
                evidence_locator="DPA-1",
                verified_by="ops",
                valid_from=(NOW - timedelta(days=10)).isoformat(),
                valid_until=(NOW - timedelta(days=1)).isoformat(),
            ),
            now=NOW,
        )
    with pytest.raises(ValueError, match="future"):
        consent.build_plan(
            _args(
                register_authorization=True,
                evidence_locator="DPA-1",
                verified_by="ops",
                valid_from=(NOW + timedelta(days=1)).isoformat(),
                valid_until=(NOW + timedelta(days=10)).isoformat(),
            ),
            now=NOW,
        )


def test_a_naive_instant_is_refused_instead_of_being_guessed() -> None:
    with pytest.raises(ValueError, match="timezone"):
        consent.build_plan(
            _args(
                register_authorization=True,
                evidence_locator="DPA-1",
                verified_by="ops",
                valid_from="2026-12-01T00:00:00",
                valid_until=(NOW + timedelta(days=30)).isoformat(),
            ),
            now=NOW,
        )


def test_the_plan_lists_the_three_writes_in_order() -> None:
    plan = consent.build_plan(
        _args(
            register_authorization=True,
            evidence_locator="DPA-2026-014#3.2",
            verified_by="legal-ops",
            valid_from=(NOW - timedelta(days=1)).isoformat(),
            valid_until=(NOW + timedelta(days=365)).isoformat(),
            assign_admin=True,
        ),
        now=NOW,
    )

    assert plan.steps == [
        "register_customer_authorization",
        "assign_project_ai_admin",
        "grant_project_ai_consent",
    ]
    assert plan.evidence_locator == "DPA-2026-014#3.2"


@pytest.mark.asyncio
async def test_it_refuses_when_the_project_does_not_exist() -> None:
    plan = consent.build_plan(_args(authorization_ref=str(uuid4())), now=NOW)
    session = _Session(project=False)

    with pytest.raises(consent.ConsentRefused, match="project"):
        await consent.apply_plan(session, plan)
    assert session.statements == [] and session.commits == 0


@pytest.mark.asyncio
async def test_it_refuses_an_authorization_that_is_revoked_or_out_of_its_window() -> None:
    plan = consent.build_plan(_args(authorization_ref=str(uuid4())), now=NOW)
    session = _Session(authorization_valid=False, admin=True)

    with pytest.raises(consent.ConsentRefused, match="authorization"):
        await consent.apply_plan(session, plan)
    assert session.commits == 0


@pytest.mark.asyncio
async def test_a_grant_by_a_non_administrator_writes_nothing() -> None:
    plan = consent.build_plan(
        _args(
            register_authorization=True,
            evidence_locator="DPA-1",
            verified_by="ops",
            valid_from=(NOW - timedelta(days=1)).isoformat(),
            valid_until=(NOW + timedelta(days=30)).isoformat(),
        ),
        now=NOW,
    )
    session = _Session(admin=False)

    with pytest.raises(consent.ConsentRefused, match="administrator"):
        await consent.apply_plan(session, plan)
    assert session.statements == [] and session.commits == 0


@pytest.mark.asyncio
async def test_the_happy_path_registers_assigns_and_records_the_grant() -> None:
    plan = consent.build_plan(
        _args(
            register_authorization=True,
            evidence_locator="DPA-2026-014#3.2",
            verified_by="legal-ops",
            valid_from=(NOW - timedelta(days=1)).isoformat(),
            valid_until=(NOW + timedelta(days=365)).isoformat(),
            assign_admin=True,
        ),
        now=NOW,
    )
    session = _Session(admin=False, tenant=plan.tenant_id)

    summary = await consent.apply_plan(session, plan)

    assert summary["steps"] == plan.steps
    assert summary["evidence_locator"] == "DPA-2026-014#3.2"
    assert session.commits == 1
    joined = " ".join(session.statements)
    assert "INSERT INTO public.project_ai_customer_authorizations" in joined
    assert "INSERT INTO public.project_ai_admin_assignments" in joined
    assert "INSERT INTO public.project_ai_authorization_events" in joined


def test_the_operator_identity_is_required_and_recorded() -> None:
    with pytest.raises(ValueError, match="--operator"):
        consent.build_plan(_args(authorization_ref=str(uuid4()), operator=""), now=NOW)

    plan = consent.build_plan(_args(authorization_ref=str(uuid4())), now=NOW)
    assert plan.operator == "g2-operador"


@pytest.mark.asyncio
async def test_the_operator_identity_reaches_the_audit_event() -> None:
    plan = consent.build_plan(_args(authorization_ref=str(uuid4())), now=NOW)
    session = _Session(authorization_valid=True, admin=True, tenant=plan.tenant_id)

    summary = await consent.apply_plan(session, plan)

    assert summary["operator"] == "g2-operador"
    event_calls = [c for c in session.calls if "project_ai_authorization_events" in c[0]]
    assert event_calls, "the grant must reach the append-only events table"
    assert event_calls[0][1]["operator"] == "g2-operador"


def test_a_revocation_needs_a_reason_and_takes_no_reference() -> None:
    with pytest.raises(ValueError, match="reason"):
        consent.build_plan(_args(revoke=True), now=NOW)

    with pytest.raises(ValueError, match="does not take"):
        consent.build_plan(
            _args(revoke=True, reason="customer_withdrew", authorization_ref=str(uuid4())), now=NOW
        )


@pytest.mark.asyncio
async def test_a_revocation_records_its_reason_and_the_operator() -> None:
    plan = consent.build_plan(
        _args(revoke=True, reason="customer_withdrew", assign_admin=True), now=NOW
    )
    session = _Session(admin=False, tenant=plan.tenant_id)

    summary = await consent.apply_plan(session, plan)

    assert summary["steps"] == ["assign_project_ai_admin", "revoke_project_ai_consent"]
    event_calls = [c for c in session.calls if "project_ai_authorization_events" in c[0]]
    assert event_calls
    params = event_calls[0][1]
    assert params["kind"] == "revoke"
    assert params["reason"] == "customer_withdrew"
    assert params["operator"] == "g2-operador"


@pytest.mark.asyncio
async def test_the_command_initializes_the_database_before_opening_a_session(monkeypatch) -> None:
    """Sin init_db() la fábrica de sesiones no existe y el comando no llega a la base."""
    order: list[str] = []

    async def fake_init_db() -> None:
        order.append("init_db")

    async def fake_close_db() -> None:
        order.append("close_db")

    @contextlib.asynccontextmanager
    async def fake_sessions(tenant):
        order.append("session")
        yield object()

    fake_database = types.ModuleType("src.core.database")
    fake_database.init_db = fake_init_db  # type: ignore[attr-defined]
    fake_database.close_db = fake_close_db  # type: ignore[attr-defined]
    fake_database.get_session_with_tenant = fake_sessions  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "src.core.database", fake_database)

    assert (
        await consent._run(
            _args(
                show=False,
                dry_run=True,
                confirm=False,
                register_authorization=True,
                evidence_locator="DPA-2026-014#3.2",
                verified_by="ops:g2",
                valid_from="2026-12-01T00:00:00+00:00",
                valid_until="2027-12-01T00:00:00+00:00",
            )
        )
        == 0
    )
    assert order == ["init_db", "session", "close_db"]
