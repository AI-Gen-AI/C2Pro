from uuid import uuid4

import pytest

from src.wbs.proposals.contracts import (
    ProposalContext,
    ProposalRejected,
    SourceRow,
    WBSInitialProposal,
    WBSProposalOrigin,
    WBSProposedNode,
    validate_proposal,
)
from src.wbs.proposals.deterministic import DeterministicProposalProvider


def _row(family, locator, label):
    return SourceRow(origin=WBSProposalOrigin(family=family, document_id=uuid4(), revision_id=uuid4(), locator=locator),
                     label=label)


def _context(*rows, profile="epc", max_levels=4):
    return ProposalContext(tenant_id=uuid4(), project_id=uuid4(), profile=profile, max_levels=max_levels, rows=rows)


@pytest.mark.asyncio
async def test_fallback_group_and_deterministic_unmatched_rows():
    schedule = _row("schedule", "S1", "Montaje y suministro de tubería")
    budget = _row("budget", "B1", "Otro alcance")
    context = _context(schedule, budget)
    provider = DeterministicProposalProvider()
    result = await provider.propose(context)
    assert result == await provider.propose(context.model_copy(update={"rows": (budget, schedule)}))
    group, *packages = result.nodes
    assert group.name == "Alcance por clasificar" and not group.work_package
    assert {node.origins[0] for node in packages} == {schedule.origin, budget.origin}
    assert all(node.work_package and node.parent_ref == group.ref for node in packages)


@pytest.mark.asyncio
async def test_invalid_inputs_do_not_invent_scope_or_drop_rows():
    provider = DeterministicProposalProvider()
    budget = _row("budget", "B1", "Soporte")
    with pytest.raises(ProposalRejected, match="APPROVED_SOURCES_REQUIRED"):
        await provider.propose(_context(budget))
    with pytest.raises(ProposalRejected, match="UNSUPPORTED_PROFILE"):
        await provider.propose(_context(budget, profile="invented"))
    with pytest.raises(ProposalRejected, match="SOURCE_SCOPE_UNAVAILABLE"):
        await provider.propose(_context(budget, _row("schedule", "S1", "…")))
    with pytest.raises(ProposalRejected, match="NODE_LIMIT"):
        await provider.propose(_context(budget, *(_row("schedule", str(i), f"Montaje {i}") for i in range(201))))


def test_shared_validation_rejects_bad_provider_output():
    row = _row("schedule", "S1", "Montaje")
    parent = WBSProposedNode(ref="p", name="Obra", rationale="Prueba", origins=(row.origin,), work_package=False)
    child = WBSProposedNode(ref="c", parent_ref="p", name="Montaje", rationale="Prueba",
                            origins=(row.origin,), work_package=True)
    context = _context(row, max_levels=1)
    def check(nodes, code, profile="epc"):
        with pytest.raises(ProposalRejected, match=code):
            validate_proposal(WBSInitialProposal(provider="model", profile=profile, nodes=nodes), context)
    check((parent, child), "PROFILE_MISMATCH", "software")
    check((child, parent), "INVALID_HIERARCHY")
    check((parent,), "INVALID_WORK_PACKAGE")
    check((parent, child), "DEPTH_LIMIT")
    check((parent, child.model_copy(update={"origins": (_row("schedule", "S2", "Gancho").origin,)})), "UNVERIFIED_ORIGIN")


@pytest.mark.asyncio
async def test_homonyms_do_not_merge_independent_rows_even_across_sources():
    schedule = _row("schedule", "Cronograma!2", "Montaje de tubería")
    budget_a = _row("budget", "Presupuesto!9", "Montaje de tubería")
    budget_b = _row("budget", "Presupuesto!10", "montaje de tuberia")
    ctx = _context(schedule, budget_a, budget_b)
    provider = DeterministicProposalProvider()
    result = await provider.propose(ctx)
    packages = [node for node in result.nodes if node.work_package]
    assert len(packages) == 3
    assert {node.origins for node in packages} == {(row.origin,) for row in ctx.rows}
    assert all("Coincidencia textual" in node.rationale and "no está acreditada" in node.rationale for node in packages)
    assert result == await provider.propose(ctx.model_copy(update={"rows": tuple(reversed(ctx.rows))}))


@pytest.mark.asyncio
async def test_numeric_label_cannot_become_an_executable_work_package():
    with pytest.raises(ProposalRejected, match="SOURCE_SCOPE_UNAVAILABLE"):
        await DeterministicProposalProvider().propose(_context(
            _row("schedule", "Cronograma!2", "Montaje"), _row("budget", "Presupuesto!3", "1.00"),
        ))
