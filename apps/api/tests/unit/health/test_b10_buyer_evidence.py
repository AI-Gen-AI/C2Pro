"""Buyer labels come from the same approved, tenant-scoped sources as the dates."""

from datetime import date, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from src.analysis.domain.contracts import StructuredSource
from src.health.adapters import b10_runtime
from src.health.adapters.b10_source_receipts import UseReceipt
from src.health.adapters.schedule_source_rows import csv_schedule_rows
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import B10Inputs, RevisionEvidence
from src.health.domain.source_approval import (
    HealthSourceUse,
    MilestoneLink,
    ScheduleBaselineUse,
    ScheduleForecastUse,
)
from tests.unit.health.test_b10_scoring import CUTOFF, NEXT_UPDATE


@pytest.mark.asyncio
@pytest.mark.parametrize("contract_is_pinned", [True, False])
async def test_schedule_buyer_references_pin_contract_and_use_approved_activity_code(
    monkeypatch: pytest.MonkeyPatch, contract_is_pinned: bool
) -> None:
    tenant, project = UUID(int=1), UUID(int=2)
    contract_doc, contract_rev, baseline_rev, forecast_rev = (UUID(int=n) for n in range(3, 7))
    fixed, relative, fixed_clause, relative_clause = (UUID(int=n) for n in range(7, 11))

    def ref(rev: UUID, when=CUTOFF):
        return RevisionEvidence(revision_id=rev, locator="fuente de prueba", observed_at=when)

    def receipt(rev: UUID, use: HealthSourceUse, data: bytes = b"") -> UseReceipt:
        rows = csv_schedule_rows(data, use.role) if data else ()
        return UseReceipt(
            UUID(int=20),
            ref(rev),
            StructuredSource(
                family="schedule",
                blob_sha256="a" * 64,
                parser_id="test",
                parser_version="1",
                row_count=len(rows),
                content_digest="b" * 64,
                health_use=use,
                health_schedule_rows=rows,
            ),
        )

    canonical = {"document_id": contract_doc, "revision_id": contract_rev, "page": 3, "page_end": 3}
    deadlines = AsyncMock(
        return_value=[
            {
                **canonical,
                "id": fixed,
                "clause_id": fixed_clause,
                "title": "Recepción de obra",
                "quote": "entrega final obligatoria",
                "due_date": date(2027, 4, 10),
                "unresolved_reason": None,
                "schedule_match": {"activity_name": "NO USAR"},
            },
            {
                **canonical,
                "id": relative,
                "clause_id": relative_clause,
                "title": "Estructura cerrada",
                "quote": "después del hito anterior",
                "due_date": None,
                "unresolved_reason": "relative_to_event",
            },
        ]
    )
    receipts = AsyncMock(
        return_value=(
            receipt(
                baseline_rev,
                ScheduleBaselineUse(
                    role="schedule_baseline",
                    contract_document_id=contract_doc,
                    milestones=(
                        MilestoneLink(
                            key="FIN-01",
                            clause_code="20.1",
                            quote_contains="entrega final",
                            completion=True,
                        ),
                        MilestoneLink(
                            key="EST-05", clause_code="20.2", quote_contains="hito anterior"
                        ),
                    ),
                ),
            ),
            receipt(
                forecast_rev,
                ScheduleForecastUse(
                    role="schedule_forecast",
                    baseline_revision_id=baseline_rev,
                    valid_until=NEXT_UPDATE,
                ),
                b"Hito,Fecha,Dato\nFIN-01,2027-04-19,Fecha prevista\nEST-05,2027-04-17,Fecha prevista\n",
            ),
        )
    )
    verified_contract = AsyncMock(
        return_value=ref(
            contract_rev, CUTOFF if contract_is_pinned else CUTOFF + timedelta(seconds=1)
        )
    )
    session = Mock()
    result_rows = Mock()
    session.execute = AsyncMock(return_value=result_rows)
    result_rows.tuples.return_value.all.return_value = [
        (fixed_clause, "20.1"),
        (relative_clause, "20.2"),
    ]
    monkeypatch.setattr(b10_runtime, "list_deadlines", deadlines)
    monkeypatch.setattr(b10_runtime, "read_health_source_receipts", receipts)
    monkeypatch.setattr(b10_runtime, "contract_receipt", verified_contract)
    result = await b10_runtime.IntegratedHealthObservations(session).read_schedule(
        project, tenant, CUTOFF
    )
    deadlines.assert_awaited_once_with(session, tenant, project)
    receipts.assert_awaited_once_with(session, tenant, project, CUTOFF)
    verified_contract.assert_awaited_once_with(session, tenant, project, contract_rev, CUTOFF)
    bindings = session.execute.await_args.args[1]
    assert (bindings["t"], bindings["p"], set(bindings["ids"])) == (
        tenant,
        project,
        {fixed_clause, relative_clause},
    )

    audit = score_b10(B10Inputs(schedule=result), cutoff=CUTOFF).schedule
    first, second = audit.inputs.milestones
    if contract_is_pinned:
        assert (audit.score, audit.inputs.coverage) == (70, "partial")
        assert (first.milestone_title, first.activity_code) == ("Recepción de obra", "FIN-01")
        assert first.clause_reference is not None
        assert first.clause_reference.model_dump() == {"number": "20.1", "page": 3, "page_end": 3}
        assert first.milestone_title_missing_reason is None
        assert first.clause_reference_missing_reason is None
        assert first.activity_code_missing_reason is None
        assert first.forecast is not None and first.forecast.source.revision_id == forecast_rev
        assert second.milestone_title == "Estructura cerrada"
        assert second.clause_reference and second.clause_reference.number == "20.2"
        assert second.activity_code is None
        assert second.activity_code_missing_reason == "activity_not_applicable"
        assert second.exclusion_reason == "Plazo sin fecha fija: depende de un hito"
    else:
        assert audit.score is None
        for row in (first, second):
            assert (row.milestone_title, row.clause_reference, row.activity_code) == (
                None,
                None,
                None,
            )
            assert row.milestone_title_missing_reason == "contract_reference_unverified"
            assert row.clause_reference_missing_reason == "contract_reference_unverified"
            assert row.activity_code_missing_reason == "contract_reference_unverified"
