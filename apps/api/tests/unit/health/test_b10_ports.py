"""TS-UD-HEALTH-B10-002: isolated dimension ports share one tenant cut-off."""

from uuid import uuid4

import pytest

from src.health.application.b10_scoring import B10ScoringService
from tests.unit.health.test_b10_scoring import CUTOFF, budget, contract, schedule


@pytest.mark.asyncio
async def test_one_port_per_dimension_and_same_cutoff():
    project, tenant = uuid4(), uuid4()
    calls = []

    class Schedule:
        async def read_schedule(self, project_id, tenant_id, cutoff):
            calls.append(("schedule", project_id, tenant_id, cutoff))
            return schedule(9)

    class Cost:
        async def read_cost(self, project_id, tenant_id, cutoff):
            calls.append(("cost", project_id, tenant_id, cutoff))
            return budget(100, 110)

    class Deliverables:
        async def read_deliverables(self, project_id, tenant_id, cutoff):
            calls.append(("deliverables", project_id, tenant_id, cutoff))
            return None

    class Contract:
        async def read_contract(self, project_id, tenant_id, cutoff):
            calls.append(("contract", project_id, tenant_id, cutoff))
            return contract()

    service = B10ScoringService(
        schedule=Schedule(), cost=Cost(), deliverables=Deliverables(), contract=Contract()
    )
    report = await service.evaluate(project, tenant, CUTOFF)
    assert [
        report.schedule.score,
        report.cost.score,
        report.deliverables.score,
        report.contract_v1.score,
    ] == [70, 0, None, 39]
    assert {row[0] for row in calls} == {"schedule", "cost", "deliverables", "contract"}
    assert {(p, t, at) for _name, p, t, at in calls} == {(project, tenant, CUTOFF)}
