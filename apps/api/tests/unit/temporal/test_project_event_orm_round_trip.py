"""Every event type a producer appends through the ORM must read back as ProjectEvent.

The producers in ``selective_review`` and ``project_graph_tasks`` append
``ProjectEventORM`` rows directly, so the write never passes the pydantic model.
The read path (``SqlAlchemyProjectEventRepository._to_domain``) does validate,
and every later ingestion of the project loads its events: one unregistered type
or one malformed reference used to fail the whole document.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.temporal.adapters.persistence.models import ProjectEventORM
from src.temporal.adapters.persistence.project_event_repository import (
    SqlAlchemyProjectEventRepository,
)
from src.temporal.domain.event_type import validate_event_type

PRODUCER_EVENT_TYPES = (
    "selective_review.findings_auto_accepted",
    "selective_review.finding_decided",
    "selective_review.coverage_decided",
    "project_graph.source_discrepancies_observed",
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _row(event_type: str, evidence_refs: list[dict[str, object]] | None = None) -> ProjectEventORM:
    return ProjectEventORM(
        event_id=uuid4(),
        project_id=uuid4(),
        tenant_id=uuid4(),
        event_type=event_type,
        payload={"state": "PROVISIONAL"},
        actor="test",
        evidence_refs=evidence_refs or [],
        occurred_at=_now(),
        created_at=_now(),
    )


def _discrepancy_reference() -> dict[str, object]:
    """The shape ``project_graph_tasks`` now writes: a real EvidenceRef."""

    document_id = uuid4()
    revision_id = uuid4()
    return {
        "ref_id": f"{document_id}:{revision_id}:primary",
        "source": "document_source_discrepancy",
        "tier": "weak",
        "locator": f'{{"document_id":"{document_id}","revision_id":"{revision_id}"}}',
    }


@pytest.mark.parametrize("event_type", PRODUCER_EVENT_TYPES)
def test_every_producer_event_type_is_registered(event_type: str) -> None:
    assert validate_event_type(event_type) == event_type


@pytest.mark.parametrize("event_type", PRODUCER_EVENT_TYPES)
def test_orm_rows_read_back_as_project_events(event_type: str) -> None:
    event = SqlAlchemyProjectEventRepository._to_domain(_row(event_type))

    assert event.event_type == event_type
    assert event.evidence_refs == []


def test_a_well_formed_discrepancy_reference_survives_the_read() -> None:
    event = SqlAlchemyProjectEventRepository._to_domain(
        _row("project_graph.source_discrepancies_observed", [_discrepancy_reference()])
    )

    assert len(event.evidence_refs) == 1
    assert event.evidence_refs[0].source == "document_source_discrepancy"


def test_legacy_discrepancy_rows_stay_readable() -> None:
    """Rows written before the reference shape was enforced keep the event usable.

    They stored document/revision keys only. The event is the append-only fact;
    dropping the unusable reference is what lets the project ingest again.
    """

    legacy = {
        "document_id": str(uuid4()),
        "revision_id": str(uuid4()),
        "source_locator": "page=1",
        "role": "primary",
    }

    event = SqlAlchemyProjectEventRepository._to_domain(
        _row("project_graph.source_discrepancies_observed", [legacy, _discrepancy_reference()])
    )

    assert event.event_type == "project_graph.source_discrepancies_observed"
    assert len(event.evidence_refs) == 1
