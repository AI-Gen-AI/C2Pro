"""Exercise the persistence result and defensive error paths for package status history."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from src.procurement.domain.package_status_risk import PackageStatus


class _ConstraintViolation(Exception):
    def __init__(self, constraint_name: str) -> None:
        super().__init__(constraint_name)
        self.constraint_name = constraint_name


class _MappingsResult:
    def __init__(self, row: dict[str, object] | None) -> None:
        self._row = row

    def one_or_none(self) -> dict[str, object] | None:
        return self._row


class _Session:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row
        self.parameters: dict[str, object] | None = None

    async def execute(self, statement: object, parameters: dict[str, object]):
        self.parameters = parameters
        return SimpleNamespace(mappings=lambda: _MappingsResult(self.row))


def _event_row(actor_id=None, effective_on=None) -> dict[str, object]:
    return {
        "id": uuid4(),
        "status": PackageStatus.IN_TRANSIT,
        "effective_on": effective_on or datetime.now(UTC).date(),
        "recorded_at": datetime.now(UTC),
        "actor_id": actor_id or uuid4(),
    }


def _route_dependencies(*, row=None, error: IntegrityError | None = None):
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    record_status = AsyncMock(return_value=row, side_effect=error)
    repo = SimpleNamespace(db=db, record_status=record_status)
    actor = SimpleNamespace(id=uuid4())
    body = plan.RecordProcurementPackageStatus(
        status=PackageStatus.IN_TRANSIT,
        effective_on=datetime.now(UTC).date(),
    )
    return db, repo, actor, body


def _integrity_error(constraint_name: str) -> IntegrityError:
    original = RuntimeError("simulated database integrity error")
    original.__cause__ = _ConstraintViolation(constraint_name)
    return IntegrityError("INSERT INTO procurement_package_status_history", {}, original)


@pytest.mark.asyncio
async def test_record_status_repository_maps_a_row_and_returns_none_for_missing_package():
    actor_id = uuid4()
    row = _event_row(actor_id=actor_id)
    session = _Session(row)
    repo = PackagePlanRepository(session, tenant_id=uuid4(), project_id=uuid4())

    stored = await repo.record_status(
        uuid4(),
        event_id=uuid4(),
        actor_id=actor_id,
        status=PackageStatus.IN_TRANSIT.value,
        effective_on=row["effective_on"],
    )

    assert stored == row
    assert session.parameters is not None
    assert session.parameters["actor"] == actor_id

    missing_session = _Session(None)
    missing_repo = PackagePlanRepository(missing_session, tenant_id=uuid4(), project_id=uuid4())
    missing = await missing_repo.record_status(
        uuid4(),
        event_id=uuid4(),
        actor_id=actor_id,
        status=PackageStatus.IN_TRANSIT.value,
        effective_on=row["effective_on"],
    )

    assert missing is None


@pytest.mark.asyncio
async def test_status_route_returns_404_when_repository_has_no_package():
    db, repo, actor, body = _route_dependencies(row=None)

    with pytest.raises(HTTPException) as exc_info:
        await plan.record_procurement_package_status(
            package_id=uuid4(),
            body=body,
            actor=actor,
            repo=repo,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Package not found"
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_route_validates_event_and_commits_successful_insert():
    actor_id = uuid4()
    row = _event_row(actor_id=actor_id)
    db, repo, actor, body = _route_dependencies(row=row)
    actor.id = actor_id

    event = await plan.record_procurement_package_status(
        package_id=uuid4(),
        body=body,
        actor=actor,
        repo=repo,
    )

    assert event.id == row["id"]
    assert event.status == PackageStatus.IN_TRANSIT
    assert event.actor_id == actor_id
    assert event.recorded_at.utcoffset().total_seconds() == 0
    db.commit.assert_awaited_once()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_route_maps_future_date_constraint_and_rolls_back():
    db_error = _integrity_error("ck_procurement_status_effective_date")
    db, repo, actor, body = _route_dependencies(error=db_error)

    with pytest.raises(HTTPException) as exc_info:
        await plan.record_procurement_package_status(
            package_id=uuid4(),
            body=body,
            actor=actor,
            repo=repo,
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "A package milestone cannot be dated in the future"
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_route_reraises_unmapped_integrity_error_after_rollback():
    db_error = _integrity_error("some_other_constraint")
    db, repo, actor, body = _route_dependencies(error=db_error)

    with pytest.raises(IntegrityError) as exc_info:
        await plan.record_procurement_package_status(
            package_id=uuid4(),
            body=body,
            actor=actor,
            repo=repo,
        )

    assert exc_info.value is db_error
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_route_reraises_integrity_error_without_driver_cause():
    db_error = IntegrityError("INSERT INTO procurement_package_status_history", {}, None)
    db, repo, actor, body = _route_dependencies(error=db_error)

    with pytest.raises(IntegrityError) as exc_info:
        await plan.record_procurement_package_status(
            package_id=uuid4(),
            body=body,
            actor=actor,
            repo=repo,
        )

    assert exc_info.value is db_error
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
