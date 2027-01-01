"""La marca de proyecto sintético: se lee de la última declaración y queda auditada.

Sin PostgreSQL: el lector se prueba con una sesión mínima que devuelve lo que devolvería la
consulta, y el plan del comando con argumentos. El comportamiento real del trigger (solo un
administrador del tenant, append-only, bloqueo del proyecto) se prueba contra PostgreSQL en
``tests/integration/analysis/test_n4_project_synthetic_egress_pg.py``.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import sys
import types
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from src.projects.adapters.persistence.project_synthetic_declaration import (
    ProjectSyntheticDeclarationState,
    SyntheticDeclarationKind,
    project_has_customer_authorization_history,
    read_project_synthetic_declaration,
    read_project_synthetic_declared,
)

_API_ROOT = Path(__file__).resolve().parents[3]
_TENANT = UUID(int=1)
_PROJECT = UUID(int=2)


class _Session:
    """Only what the readers use: one scalar or one row."""

    def __init__(self, value: object) -> None:
        self.value = value
        self.statements: list[str] = []
        self.parameters: list[dict[str, object]] = []

    async def scalar(self, statement: object, parameters: dict[str, object] | None = None):
        self.statements.append(str(statement))
        self.parameters.append(parameters or {})
        return self.value

    async def execute(self, statement: object, parameters: dict[str, object] | None = None):
        self.statements.append(str(statement))
        self.parameters.append(parameters or {})
        value = self.value

        class _Result:
            def first(self):
                return value

            def all(self):
                return value

        return _Result()


@pytest.mark.asyncio
async def test_a_declared_project_reads_as_synthetic() -> None:
    session = _Session("declare")

    assert await read_project_synthetic_declared(session, _TENANT, _PROJECT) is True
    assert "project_synthetic_data_declarations" in session.statements[0]
    assert "ORDER BY declaration_sequence DESC" in session.statements[0]
    assert session.parameters[0] == {"tenant": _TENANT, "project": _PROJECT}


@pytest.mark.asyncio
async def test_a_withdrawn_mark_or_no_declaration_is_not_synthetic() -> None:
    assert await read_project_synthetic_declared(_Session("withdraw"), _TENANT, _PROJECT) is False
    assert await read_project_synthetic_declared(_Session(None), _TENANT, _PROJECT) is False


@pytest.mark.asyncio
async def test_an_unreadable_answer_keeps_the_customer_authorization_requirement() -> None:
    """A value the query never produces (garbage, a failed decode) is not an exemption."""
    assert await read_project_synthetic_declared(_Session("DECLARE"), _TENANT, _PROJECT) is False


@pytest.mark.asyncio
async def test_customer_authorization_history_comes_from_both_tables() -> None:
    """Una autorización registrada, una concesión o una revocación son historial del cliente."""
    session = _Session(True)

    assert await project_has_customer_authorization_history(session, _TENANT, _PROJECT) is True
    assert "project_ai_authorization_events" in session.statements[0]
    assert "project_ai_customer_authorizations" in session.statements[0]
    assert session.parameters[0] == {"tenant": _TENANT, "project": _PROJECT}


@pytest.mark.asyncio
async def test_an_unreadable_history_answer_keeps_the_customer_requirement() -> None:
    """Solo un False explícito abre la exención: un valor que la consulta no produce no la abre."""
    assert await project_has_customer_authorization_history(_Session(False), _TENANT, _PROJECT) is False
    assert await project_has_customer_authorization_history(_Session(None), _TENANT, _PROJECT) is True


@pytest.mark.asyncio
async def test_the_read_state_names_the_last_decision_and_who_took_it() -> None:
    operator = "ops:g2"
    actor = uuid4()
    session = _Session(("declare", "2027-01-01T09:00:00+00:00", operator, actor))

    state = await read_project_synthetic_declaration(session, _TENANT, _PROJECT)

    assert state == ProjectSyntheticDeclarationState(
        declared=True,
        kind="declare",
        declared_at="2027-01-01T09:00:00+00:00",
        operator_identity=operator,
        actor_id=actor,
    )


@pytest.mark.asyncio
async def test_a_project_without_declarations_is_not_synthetic() -> None:
    state = await read_project_synthetic_declaration(_Session(None), _TENANT, _PROJECT)

    assert state.declared is False and state.kind is None and state.declared_at is None


def _load_script():
    """The operator command lives under scripts/, outside the importable src tree."""
    path = _API_ROOT / "scripts" / "project_synthetic_mark.py"
    spec = importlib.util.spec_from_file_location("project_synthetic_mark", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _args(**overrides: object) -> argparse.Namespace:
    base = {
        "tenant_id": str(_TENANT),
        "project_id": str(_PROJECT),
        "actor_id": str(uuid4()),
        "operator": "ops:g2",
        "declare": True,
        "withdraw": False,
        "reason": "proyecto de prueba E2E con datos sintéticos",
    }
    return argparse.Namespace(**(base | overrides))


def test_the_command_needs_an_operator_and_a_reason() -> None:
    script = _load_script()

    with pytest.raises(ValueError):
        script.build_plan(_args(operator="  "))
    with pytest.raises(ValueError):
        script.build_plan(_args(reason=""))
    with pytest.raises(ValueError):
        script.build_plan(_args(actor_id=None))
    with pytest.raises(ValueError):
        script.build_plan(_args(operator="x" * 129))
    with pytest.raises(ValueError):
        script.build_plan(_args(reason="x" * 257))


def test_the_command_declares_or_withdraws_but_never_both() -> None:
    script = _load_script()

    with pytest.raises(ValueError):
        script.build_plan(_args(declare=False, withdraw=False))
    with pytest.raises(ValueError):
        script.build_plan(_args(declare=True, withdraw=True))

    declared = script.build_plan(_args())
    assert declared.kind is SyntheticDeclarationKind.DECLARE
    assert declared.steps == ["declare_project_synthetic_mark"]

    withdrawn = script.build_plan(_args(declare=False, withdraw=True))
    assert withdrawn.kind is SyntheticDeclarationKind.WITHDRAW
    assert withdrawn.steps == ["withdraw_project_synthetic_mark"]


def test_the_migration_and_its_supabase_mirror_carry_the_same_sql() -> None:
    """Numbered from the Alembic head, with its Supabase mirror written from the same source."""
    fake = types.ModuleType("alembic")
    fake.op = types.SimpleNamespace(execute=lambda *a, **k: None)  # type: ignore[attr-defined]
    sys.modules.setdefault("alembic", fake)
    migration_path = (
        _API_ROOT / "alembic" / "versions" / "20270101_0001_project_synthetic_mark.py"
    )
    spec = importlib.util.spec_from_file_location("project_synthetic_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    mirror = _API_ROOT.parents[1] / "supabase" / "migrations" / migration.SUPABASE_MIRROR

    assert mirror.read_text(encoding="utf-8") == migration.supabase_sql()
    assert migration.down_revision == "20261230_0004"


@pytest.mark.asyncio
async def test_the_command_initializes_the_database_before_opening_a_session(monkeypatch) -> None:
    """Sin init_db() la fábrica de sesiones no existe y el comando no llega a la base."""
    script = _load_script()
    order: list[str] = []

    async def fake_init_db() -> None:
        order.append("init_db")

    async def fake_close_db() -> None:
        order.append("close_db")

    @contextlib.asynccontextmanager
    async def fake_sessions(tenant):
        order.append("session")
        yield _Session(None)

    fake_database = types.ModuleType("src.core.database")
    fake_database.init_db = fake_init_db  # type: ignore[attr-defined]
    fake_database.close_db = fake_close_db  # type: ignore[attr-defined]
    fake_database.get_session_with_tenant = fake_sessions  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "src.core.database", fake_database)

    assert await script._run(_args(show=True)) == 0
    assert order == ["init_db", "session", "close_db"]
