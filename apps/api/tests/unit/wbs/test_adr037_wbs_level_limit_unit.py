"""ADR-037 level limit: fast unit coverage with a scripted session (PostgreSQL proof lives in the integration suite)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from src.core.exceptions import C2ProException
from src.wbs.adapters.http import governed_change_router as router
from src.wbs.adapters.persistence.governance_repository import Actor
from src.wbs.application.governed_change_service import (
    WBSChangeSetInvalidError,
    WBSGovernanceForbiddenError,
    WBSGovernedChangeService,
    WBSProjectNotFoundError,
)
from src.wbs.domain.governance import ActorKind, CandidateNode
from src.wbs.domain.governed_change import exceeds_wbs_level_limit




def _chain(depth: int) -> list[CandidateNode]:
    ids = [uuid4() for _ in range(depth)]
    return [CandidateNode(node_id=n, parent_id=ids[i - 1] if i else None, sort_order=1, code=None, name=f"n{i}")
            for i, n in enumerate(ids)]


def test_depth_counts_from_the_top_level_node() -> None:
    assert not exceeds_wbs_level_limit(_chain(4), 4)
    assert exceeds_wbs_level_limit(_chain(5), 4)
    assert not exceeds_wbs_level_limit(_chain(5), 5)
    assert exceeds_wbs_level_limit(_chain(6), 5)
    assert not exceeds_wbs_level_limit([], 1)


def test_a_malformed_candidate_is_bounded() -> None:
    a, b = uuid4(), uuid4()
    cycle = [CandidateNode(a, b, 1, None, "a"), CandidateNode(b, a, 1, None, "b")]
    assert not exceeds_wbs_level_limit(cycle, 1)  # unreachable from a top-level node
    root = uuid4()
    twice = [CandidateNode(root, None, 1, None, "r"), CandidateNode(root, None, 2, None, "r again")]
    assert not exceeds_wbs_level_limit(twice, 1)


class _Session:
    def __init__(self, *values: Any) -> None:
        self.values = list(values)
        self.executed: list[Any] = []

    async def scalar(self, _query: Any) -> Any:
        return self.values.pop(0)

    async def execute(self, statement: Any) -> None:
        self.executed.append(statement)


def _service(session: _Session, baseline: Any = None) -> WBSGovernedChangeService:
    service = WBSGovernedChangeService.__new__(WBSGovernedChangeService)
    service.session = session  # type: ignore[assignment]

    async def current_baseline(*_: Any) -> Any:
        return baseline

    service.repo = SimpleNamespace(current_baseline=current_baseline)  # type: ignore[assignment]
    return service


ADMIN = Actor(user_id=uuid4(), kind=ActorKind.HUMAN, role="admin")


@pytest.mark.asyncio
async def test_reads_the_stored_limit_or_reports_a_missing_project() -> None:
    assert await _service(_Session(3)).get_max_wbs_levels(uuid4(), uuid4()) == 3
    with pytest.raises(WBSProjectNotFoundError):
        await _service(_Session(None)).get_max_wbs_levels(uuid4(), uuid4())


@pytest.mark.asyncio
async def test_only_a_human_admin_may_set_a_valid_limit() -> None:
    for actor in (Actor(uuid4(), ActorKind.HUMAN, "user"), Actor(uuid4(), ActorKind.AI, "admin")):
        with pytest.raises(WBSGovernanceForbiddenError):
            await _service(_Session()).set_max_wbs_levels(project_id=uuid4(), tenant_id=uuid4(), actor=actor,
                                                         max_levels=5)
    for bad in (0, 6, True, "4"):
        with pytest.raises(WBSChangeSetInvalidError):
            await _service(_Session()).set_max_wbs_levels(project_id=uuid4(), tenant_id=uuid4(), actor=ADMIN,
                                                         max_levels=bad)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_the_limit_is_stored_without_a_baseline_and_never_cuts_an_approved_depth() -> None:
    session = _Session(uuid4())
    assert await _service(session).set_max_wbs_levels(project_id=uuid4(), tenant_id=uuid4(), actor=ADMIN,
                                                      max_levels=5) == 5
    assert len(session.executed) == 1
    deep = _Session(uuid4(), 4)  # approved depth index 4 == five levels
    with pytest.raises(C2ProException) as excinfo:
        await _service(deep, baseline=object()).set_max_wbs_levels(
            project_id=uuid4(), tenant_id=uuid4(), actor=ADMIN, max_levels=4)
    assert excinfo.value.code == "WBS_LIMIT_BELOW_APPROVED_DEPTH" and not deep.executed
    ok = _Session(uuid4(), 2)
    assert await _service(ok, baseline=object()).set_max_wbs_levels(
        project_id=uuid4(), tenant_id=uuid4(), actor=ADMIN, max_levels=3) == 3
    empty = _Session(uuid4(), None)
    assert await _service(empty, baseline=object()).set_max_wbs_levels(
        project_id=uuid4(), tenant_id=uuid4(), actor=ADMIN, max_levels=1) == 1


@pytest.mark.asyncio
async def test_router_delegates_to_the_service_with_the_session_actor() -> None:
    seen: dict[str, Any] = {}

    class Service:
        async def get_max_wbs_levels(self, project_id: Any, tenant_id: Any) -> int:
            return 4

        async def set_max_wbs_levels(self, **kwargs: Any) -> int:
            seen.update(kwargs)
            return kwargs["max_levels"]

    user = SimpleNamespace(id=uuid4(), tenant_id=uuid4(), role="admin")
    got = await router.get_wbs_level_limit(uuid4(), user, Service())  # type: ignore[arg-type]
    assert got.max_levels == 4
    put = await router.set_wbs_level_limit(uuid4(), router.WBSLevelLimit(max_levels=5), user, Service())  # type: ignore[arg-type]
    assert put.max_levels == 5 and seen["actor"].user_id == user.id and seen["actor"].role == "admin"
