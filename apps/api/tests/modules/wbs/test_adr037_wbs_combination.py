from uuid import UUID

import pytest

from src.wbs.proposals.combination import CombinationInvalid, Placement, plan_additions
from src.wbs.proposals.contracts import ProposalContext, SourceRow, WBSProposalOrigin
from src.wbs.proposals.deterministic import DeterministicProposalProvider


@pytest.fixture
def imported():
    return (
        {"source_ref": "S!A2", "name": "Contenedor", "normalized_code": "prop-1"},
        {
            "source_ref": "S!A3",
            "parent_source_ref": "S!A2",
            "name": "Paquete existente",
            "normalized_code": "A.1",
            "control_level": "work_package",
        },
    )


async def _proposal(profile):
    schedule, budget = (
        ("Montaje estructura", "Suministro de equipos")
        if profile == "epc"
        else ("Autenticación SSO", "Informes de acceso")
    )
    uses = (
        WBSProposalOrigin(
            family="schedule",
            document_id=UUID(int=1),
            revision_id=UUID(int=2),
            locator="B3",
        ),
        WBSProposalOrigin(
            family="budget",
            document_id=UUID(int=3),
            revision_id=UUID(int=4),
            locator="A9",
        ),
    )
    return await DeterministicProposalProvider().propose(
        ProposalContext(
            tenant_id=UUID(int=5),
            project_id=UUID(int=6),
            profile=profile,
            max_levels=4,
            rows=tuple(
                SourceRow(origin=source, label=label)
                for source, label in zip(uses, (schedule, budget), strict=True)
            ),
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", ["epc", "software"])
async def test_combination_selects_one_package_without_changing_the_import(
    imported, profile
):
    proposal = await _proposal(profile)
    selected, other = [node for node in proposal.nodes if node.work_package]
    (result,) = plan_additions(
        rows=imported,
        proposal=proposal,
        placements=(Placement(selected.ref, "S!A2"),),
        max_levels=4,
    )
    assert result.node is selected and result.node.origins == selected.origins
    assert result.node.ref != other.ref and result.parent_import_ref == "S!A2"
    assert result.code == "PROP-2"
    assert imported[1]["control_level"] == "work_package"


@pytest.mark.asyncio
async def test_combination_uses_explicit_root_and_stable_codes(imported):
    proposal = await _proposal("epc")
    first, second = [node for node in proposal.nodes if node.work_package]
    options = [Placement(second.ref, "S!A2"), Placement(first.ref, None)]
    result = plan_additions(
        rows=imported, proposal=proposal, placements=options, max_levels=4
    )
    assert [(a.node.ref, a.parent_import_ref, a.code) for a in result] == [
        (first.ref, None, "PROP-2"),
        (second.ref, "S!A2", "PROP-3"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "unselected",
        "missing_parent",
        "leaf_parent",
        "duplicate",
        "group",
        "depth",
        "codes",
    ],
)
async def test_combination_refuses_the_whole_invalid_selection(imported, failure):
    proposal = await _proposal("epc")
    selected = next(node for node in proposal.nodes if node.work_package)
    group = next(node for node in proposal.nodes if not node.work_package)
    good = Placement(selected.ref, "S!A2")
    rows, max_levels = imported, 4
    options, expected = {
        "unselected": ([], "WBS_COMBINATION_SELECTION_REQUIRED"),
        "missing_parent": (
            [Placement(selected.ref, "S!A9")],
            "WBS_COMBINATION_INVALID_PLACEMENT",
        ),
        "leaf_parent": (
            [Placement(selected.ref, "S!A3")],
            "WBS_COMBINATION_INVALID_PLACEMENT",
        ),
        "duplicate": ([good, good], "WBS_COMBINATION_DUPLICATE_SELECTION"),
        "group": ([Placement(group.ref, None)], "WBS_COMBINATION_INVALID_SUGGESTION"),
        "depth": ([good], "WBS_COMBINATION_DEPTH_LIMIT"),
        "codes": ([good], "WBS_COMBINATION_DUPLICATE_CODE"),
    }[failure]
    if failure == "depth":
        rows, max_levels = imported[:1], 1
    if failure == "codes":
        rows = (imported[0], {**imported[1], "normalized_code": "PROP-1"})
    with pytest.raises(CombinationInvalid, match=expected):
        plan_additions(
            rows=rows, proposal=proposal, placements=options, max_levels=max_levels
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["no_rows", "model", "limit", "duplicate_ref", "orphan", "import_too_deep"])
async def test_combination_rejects_non_materializable_inputs(imported, scenario):
    proposal = await _proposal("epc")
    selected = next(node for node in proposal.nodes if node.work_package)
    rows, max_levels, error = imported, 4, "WBS_COMBINATION_INVALID_SOURCE"
    if scenario == "no_rows":
        rows = ()
    elif scenario == "model":
        proposal = proposal.model_copy(update={"provider": "model"})
    elif scenario == "limit":
        max_levels = 6
    elif scenario == "duplicate_ref":
        rows, error = (imported[0], imported[0]), "WBS_COMBINATION_INVALID_IMPORT_HIERARCHY"
    elif scenario == "orphan":
        rows, error = tuple(reversed(imported)), "WBS_COMBINATION_INVALID_IMPORT_HIERARCHY"
    else:
        max_levels, error = 1, "WBS_COMBINATION_DEPTH_LIMIT"
    with pytest.raises(CombinationInvalid, match=error):
        plan_additions(rows=rows, proposal=proposal, placements=[Placement(selected.ref, None)], max_levels=max_levels)
