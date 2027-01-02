"""ADR-037 D3/D4 en PostgreSQL real: el plazo del paquete se guarda, se relee y no se pisa.

El cronograma y su aprobación son los mismos fixtures sintéticos que usa la prueba de la
fecha necesaria en obra; lo que se ejerce aquí es la escritura del plazo y su versión.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from tests.modules.integration.test_adr037_approved_need_date_pg import _schedule_world

pytestmark = pytest.mark.asyncio

ON_SITE = date(2026, 11, 1)


async def _package(repo, w) -> tuple[object, dict]:
    package_id = uuid4()
    await repo.create(package_id, {
        "reference": "RV-P01", "name": "Estructura metálica", "wbs_node_id": w["node"],
        "incoterm_code": None, "incoterm_place": None,
    }, [])
    row = await repo.read_timing(package_id)
    assert row is not None
    return package_id, row


def _values(row: dict, link) -> dict:
    return {
        "required_on_site": ON_SITE,
        "need_activity_key": "ACT-100",
        "need_activity_locator": "Sheet!2",
        "need_activity_link_event_id": link.event_id,
        "order_origin": "user_confirmed",
        "order_ref": f"purchase-plan-timing:{row['id']}",
    }


def _steps() -> list[dict]:
    return [
        {"id": uuid4(), "stage": "fabrication", "calendar_days": 45,
         "evidence_origin": "approved_source", "evidence_ref": "contrato.pdf:3", "predecessors": []},
        {"id": uuid4(), "stage": "transport", "calendar_days": 10,
         "evidence_origin": "user_confirmed", "evidence_ref": "correo del proveedor", "predecessors": ["fabrication"]},
        {"id": uuid4(), "stage": "inspection_or_fat", "calendar_days": 0,
         "evidence_origin": "user_confirmed", "evidence_ref": "No aplica", "predecessors": []},
        {"id": uuid4(), "stage": "customs", "calendar_days": 0,
         "evidence_origin": "user_confirmed", "evidence_ref": "No aplica", "predecessors": []},
    ]


async def test_a_saved_deadline_is_read_back_with_its_stages_and_version(
    db, test_session_factory, tmp_path,
):
    w, _, _, _, _, _, _, link = await _schedule_world(db, test_session_factory, tmp_path)
    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        package_id, row = await _package(repo, w)
        assert row["timing_version"] == 1 and row["required_on_site"] is None

        assert await repo.save_timing(
            package_id, expected_version=1, values=_values(row, link), steps=_steps(),
            actor_id=w["actor"],
        )
        await session.commit()

    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        saved = await repo.read_timing(package_id)
        assert saved is not None
        assert saved["timing_version"] == 2
        assert saved["required_on_site"] == ON_SITE
        assert saved["need_activity_key"] == "ACT-100"
        assert saved["need_activity_link_event_id"] == link.event_id
        assert saved["timing_confirmed_at"] is None
        assert {step["stage"]: step["calendar_days"] for step in saved["route_steps"]} == {
            "fabrication": 45, "transport": 10, "inspection_or_fat": 0, "customs": 0,
        }
        # El plan lee la fecha guardada y sigue sin límite: nadie la ha confirmado.
        snapshot = await repo.read_plan_snapshot(as_of=ON_SITE)
        packages = {row["id"]: row for row in snapshot["packages"]}
        assert packages[package_id]["required_on_site"] == ON_SITE.isoformat() or \
            packages[package_id]["required_on_site"] == ON_SITE
        assert packages[package_id]["timing_confirmed_at"] is None


async def test_a_stale_version_does_not_overwrite_the_saved_deadline(
    db, test_session_factory, tmp_path,
):
    w, _, _, _, _, _, _, link = await _schedule_world(db, test_session_factory, tmp_path)
    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        package_id, row = await _package(repo, w)
        assert await repo.save_timing(
            package_id, expected_version=1, values=_values(row, link), steps=_steps(), actor_id=w["actor"],
        )
        await session.commit()

    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        # La versión que leyó el segundo editor ya no es la de la base.
        assert not await repo.save_timing(
            package_id, expected_version=1,
            values={**_values(row, link), "required_on_site": date(2027, 1, 1)},
            steps=_steps(), actor_id=w["actor"],
        )
        await session.commit()

    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        current = await repo.read_timing(package_id)
        assert current is not None
        assert current["required_on_site"] == ON_SITE
        assert current["timing_version"] == 2


async def test_confirmation_is_recorded_with_who_and_when(db, test_session_factory, tmp_path):
    w, _, _, _, _, _, _, link = await _schedule_world(db, test_session_factory, tmp_path)
    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        package_id, row = await _package(repo, w)
        assert await repo.save_timing(
            package_id, expected_version=1, values=_values(row, link), steps=_steps(), actor_id=w["actor"],
        )
        await session.commit()

    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        confirmed_at = datetime.now(UTC)
        assert await repo.save_timing(
            package_id, expected_version=2, values=_values(row, link), steps=_steps(),
            actor_id=w["actor"], confirmed_at=confirmed_at, confirmed_by=w["actor"],
        )
        await session.commit()

    async with test_session_factory() as session:
        repo = PackagePlanRepository(session, w["tenant"], w["project"])
        current = await repo.read_timing(package_id)
        assert current is not None
        assert current["timing_version"] == 3
        assert current["timing_confirmed_by"] == w["actor"]
        assert current["timing_confirmed_at"] is not None
