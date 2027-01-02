"""El plazo del paquete se escribe con la fecha que resuelve el servidor y con su versión."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.adapters.persistence.approved_need_date import NeedDateMissing

pytestmark = pytest.mark.asyncio

APPROVED_START = date(2027, 3, 15)


def _row(**over):
    row = {
        "id": uuid4(), "wbs_node_id": uuid4(), "baseline_id": uuid4(),
        "required_on_site": None, "need_activity_key": None, "need_activity_locator": None,
        "need_activity_link_event_id": None, "route_order_evidence_origin": None,
        "route_order_evidence_ref": None, "timing_confirmed_at": None, "timing_confirmed_by": None,
        "timing_version": 1, "route_steps": [],
    }
    row.update(over)
    return row


def _repo(*, current, saved=None):
    db = SimpleNamespace(scalar=AsyncMock(return_value=uuid4()), commit=AsyncMock())
    return SimpleNamespace(
        db=db, scope={"tenant": uuid4(), "project": uuid4()},
        read=AsyncMock(return_value=[{"wbs_node_id": current["wbs_node_id"],
                                      "baseline_id": current["baseline_id"]}]),
        read_timing=AsyncMock(side_effect=[current, saved or current]),
        save_timing=AsyncMock(return_value=True),
    )


def _resolved(*, baseline_id, value=APPROVED_START, key="ACT-1", locator="Plan!2"):
    return SimpleNamespace(
        value=value, milestone_key=key, row_locator=locator,
        approval=SimpleNamespace(revision_id=uuid4(), locator=locator),
        link_evidence=SimpleNamespace(event_id=uuid4(), wbs_baseline_id=baseline_id,
                                      wbs_node_id=uuid4()),
    )


def _body(**over):
    body = plan.SavePackageTiming(expected_version=0, link_event_id=uuid4(), steps=[])
    return body.model_copy(update=over)


async def test_saving_takes_the_date_from_the_approved_activity(monkeypatch):
    current = _row()
    repo = _repo(current=current)
    resolved = _resolved(baseline_id=current["baseline_id"])
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date", AsyncMock(return_value=resolved))
    steps = [plan.PackageTimingStep(stage="fabrication", calendar_days=45,
                                    evidence_ref="contrato.pdf:3", predecessors=[])]

    result = await plan.save_package_timing(
        current["id"], _body(steps=steps), actor=SimpleNamespace(id=uuid4()), repo=repo, reader=object(),
    )

    kwargs = repo.save_timing.await_args.kwargs
    assert kwargs["values"]["required_on_site"] == APPROVED_START
    assert kwargs["values"]["need_activity_key"] == "ACT-1"
    assert kwargs["values"]["order_origin"] == "user_confirmed"
    assert kwargs["steps"][0]["evidence_origin"] == "user_confirmed"
    assert kwargs["steps"][0]["stage"] == "fabrication"
    assert kwargs["steps"][0]["predecessors"] == []
    assert kwargs["expected_version"] == 1
    repo.db.commit.assert_awaited_once()
    assert result.version == 0


async def test_a_stale_version_is_a_conflict_not_a_silent_overwrite(monkeypatch):
    current = _row(timing_version=4)
    repo = _repo(current=current)
    repo.save_timing = AsyncMock(return_value=False)
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date",
                        AsyncMock(return_value=_resolved(baseline_id=current["baseline_id"])))

    with pytest.raises(HTTPException) as exc_info:
        await plan.save_package_timing(current["id"], _body(expected_version=3),
                                       actor=SimpleNamespace(id=uuid4()), repo=repo, reader=object())

    assert exc_info.value.status_code == 409
    repo.db.commit.assert_not_awaited()


@pytest.mark.parametrize("case", ["missing_link", "other_baseline"])
async def test_an_unverifiable_or_foreign_link_never_reaches_storage(monkeypatch, case):
    current = _row()
    repo = _repo(current=current)
    if case == "missing_link":
        resolve = AsyncMock(return_value=NeedDateMissing.UNVERIFIED_LINK)
    else:
        baseline = uuid4() if case == "other_baseline" else current["baseline_id"]
        resolve = AsyncMock(return_value=_resolved(baseline_id=baseline))
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date", resolve)

    with pytest.raises(HTTPException) as exc_info:
        await plan.save_package_timing(current["id"], _body(), actor=SimpleNamespace(id=uuid4()),
                                       repo=repo, reader=object())

    assert exc_info.value.status_code == 422
    repo.save_timing.assert_not_awaited()
    repo.db.commit.assert_not_awaited()


async def test_confirming_requires_the_saved_activity_to_still_match(monkeypatch):
    current = _row(required_on_site=APPROVED_START, need_activity_key="ACT-1",
                   need_activity_locator="Plan!2", need_activity_link_event_id=uuid4(),
                   route_order_evidence_origin="user_confirmed",
                   route_order_evidence_ref="purchase-plan-timing:x")
    repo = _repo(current=current)
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date",
                        AsyncMock(return_value=_resolved(baseline_id=current["baseline_id"], value=date(2027, 4, 1))))

    with pytest.raises(HTTPException) as exc_info:
        await plan.confirm_package_timing(current["id"], plan.ConfirmPackageTiming(expected_version=0),
                                          actor=SimpleNamespace(id=uuid4()), repo=repo, reader=object())

    assert exc_info.value.status_code == 422
    repo.save_timing.assert_not_awaited()


async def test_confirming_records_who_confirmed_and_the_new_version(monkeypatch):
    editor = uuid4()
    current = _row(required_on_site=APPROVED_START, need_activity_key="ACT-1",
                   need_activity_locator="Plan!2", need_activity_link_event_id=uuid4(),
                   route_order_evidence_origin="user_confirmed",
                   route_order_evidence_ref="purchase-plan-timing:x", timing_version=2)
    confirmed_row = {**current, "timing_version": 3, "timing_confirmed_at": datetime.now(UTC),
                     "timing_confirmed_by": editor}
    repo = _repo(current=current, saved=confirmed_row)
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date",
                        AsyncMock(return_value=_resolved(baseline_id=current["baseline_id"])))

    result = await plan.confirm_package_timing(
        current["id"], plan.ConfirmPackageTiming(expected_version=1),
        actor=SimpleNamespace(id=editor), repo=repo, reader=object(),
    )

    kwargs = repo.save_timing.await_args.kwargs
    assert kwargs["confirmed_by"] == editor
    assert kwargs["expected_version"] == 2
    assert result.confirmed is True
    assert result.confirmed_by == editor


async def test_nothing_to_confirm_when_no_timing_was_saved(monkeypatch):
    current = _row()
    repo = _repo(current=current)
    resolve = AsyncMock()
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date", resolve)

    with pytest.raises(HTTPException) as exc_info:
        await plan.confirm_package_timing(current["id"], plan.ConfirmPackageTiming(expected_version=0),
                                          actor=SimpleNamespace(id=uuid4()), repo=repo, reader=object())

    assert exc_info.value.status_code == 409
    resolve.assert_not_awaited()


def _step(**over):
    base = {"stage": "fabrication", "calendar_days": 10, "evidence_ref": "contrato.pdf:3"}
    base.update(over)
    return plan.PackageTimingStep(**base)


@pytest.mark.parametrize("case", ["duplicada", "depende_de_si", "depende_de_fuera", "dias_de_mas", "referencia_vacia"])
def test_what_the_database_would_reject_is_rejected_here_with_422(case):
    """Las restricciones de la base no pueden llegar como un 500."""

    # Cada caso se construye al pedirlo: si se construyeran todos de golpe, el primero que
    # no valida tumbaría el resto antes de llegar a su comprobación.
    build = {
        "duplicada": lambda: [_step(), _step(calendar_days=5)],
        "depende_de_si": lambda: [_step(predecessors=["fabrication"])],
        "depende_de_fuera": lambda: [_step(predecessors=["transport"])],
        "dias_de_mas": lambda: [_step(calendar_days=3651)],
        "referencia_vacia": lambda: [_step(evidence_ref="   ")],
    }[case]
    with pytest.raises(ValidationError):
        plan.SavePackageTiming(expected_version=0, link_event_id=uuid4(), steps=build())


async def test_without_an_answer_about_the_order_no_order_evidence_is_signed(monkeypatch):
    current = _row()
    repo = _repo(current=current)
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date",
                        AsyncMock(return_value=_resolved(baseline_id=current["baseline_id"])))
    # Ninguna etapa dice de qué depende: el orden queda desconocido, no «confirmado».
    steps = [_step(stage="fabrication"), _step(stage="transport")]

    await plan.save_package_timing(current["id"], _body(steps=steps),
                                   actor=SimpleNamespace(id=uuid4()), repo=repo, reader=object())

    kwargs = repo.save_timing.await_args.kwargs
    assert kwargs["values"]["order_origin"] is None
    assert kwargs["values"]["order_ref"] is None
    assert all(step["predecessors"] is None for step in kwargs["steps"])
