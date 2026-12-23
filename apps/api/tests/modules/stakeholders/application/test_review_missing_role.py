"""TS-JV1-ROLE-REVIEW-001: missing-role previews are not registered roles."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.stakeholders.application.review_missing_role import RoleProposalReview
from src.stakeholders.application.role_contract_evidence import (
    ContractRoleExcerpt,
    ContractRoleLocator,
)
from src.stakeholders.domain.missing_role import (
    MissingRoleCode,
    MissingRoleError,
    MissingRoleModelChoice,
    ProjectRoleProfile,
    RoleCoverage,
    role_label,
)


def _setup():
    project, tenant, user = uuid4(), uuid4(), uuid4()
    evidence = ContractRoleLocator(
        document_id=uuid4(), revision_id=uuid4(), clause_id=uuid4(), clause="3.4"
    )
    source, model, repo = AsyncMock(), AsyncMock(), AsyncMock()
    source.load.return_value = (
        ContractRoleExcerpt(evidence, "Se realizarán inspecciones de calidad de la obra."),
    )
    repo.may_edit.return_value = True
    repo.read_coverage.return_value = RoleCoverage(frozenset({evidence.revision_id}), frozenset())
    model.propose.return_value = (
        MissingRoleModelChoice(MissingRoleCode.QUALITY, 1, "inspecciones de calidad"),
    )
    repo.save_pending.side_effect = lambda **kwargs: kwargs["drafts"]
    return (
        RoleProposalReview(source, model, repo),
        (source, model, repo),
        (tenant, project, user),
        evidence,
    )


async def test_preview_saves_reviewable_draft_but_never_registers_a_role() -> None:
    review, (_, model, repo), (tenant, project, user), evidence = _setup()
    [draft] = await review.preview(
        tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
    )
    assert draft.label == "Control de calidad"
    assert draft.origin_label == "propuesto por C2Pro"
    assert draft.rationale and draft.locator == evidence
    assert not hasattr(draft, "supporting_phrase")
    assert not hasattr(draft, "sanitized_text")
    [model_input] = model.propose.await_args.kwargs["excerpts"]
    assert model_input.reference == 1 and "inspecciones" in model_input.text
    assert not hasattr(model_input, "locator")
    assert repo.save_pending.await_args.kwargs["reviewed_revisions"] == frozenset(
        {evidence.revision_id}
    )
    repo.accept_pending.assert_not_awaited()


async def test_only_explicit_accept_invokes_the_scoped_registration() -> None:
    review, (source, model, repo), (tenant, project, user), _ = _setup()
    pending_id = uuid4()
    outcome = await review.accept(
        tenant_id=tenant, project_id=project, user_id=user, proposal_id=pending_id
    )
    repo.accept_pending.assert_awaited_once_with(
        tenant_id=tenant, project_id=project, user_id=user, proposal_id=pending_id
    )
    assert outcome is repo.accept_pending.return_value
    model.propose.assert_not_awaited()
    source.load.assert_not_awaited()


@pytest.mark.parametrize(
    ("reason", "error"),
    [
        ("not_editor", "edit_forbidden"),
        ("stale_sources", "current_contract_roles_not_verified"),
        ("missing_coverage", "current_contract_roles_not_verified"),
    ],
)
async def test_preview_never_calls_provider_without_authorized_complete_current_scope(
    reason: str, error: str
) -> None:
    review, (source, model, repo), (tenant, project, user), _ = _setup()
    if reason == "not_editor":
        repo.may_edit.return_value = False
    elif reason == "missing_coverage":
        repo.read_coverage.return_value = None
    else:
        repo.read_coverage.return_value = RoleCoverage(frozenset({uuid4()}), frozenset())
    with pytest.raises(MissingRoleError, match=error):
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
    if reason == "not_editor":
        source.load.assert_not_awaited()
    model.propose.assert_not_awaited()
    repo.save_pending.assert_not_awaited()


@pytest.mark.parametrize(
    "choice",
    [
        MissingRoleModelChoice(MissingRoleCode.QUALITY, 0, "inspecciones de calidad"),
        MissingRoleModelChoice(MissingRoleCode.QUALITY, 2, "inspecciones de calidad"),
        MissingRoleModelChoice(MissingRoleCode.QUALITY, 1, "frase inventada de calidad"),
        MissingRoleModelChoice(MissingRoleCode.QUALITY, 1, "de la obra"),
        MissingRoleModelChoice(MissingRoleCode.RELEASE_GOVERNANCE, 1, "inspecciones de calidad"),
    ],
)
async def test_unrelated_or_unbound_model_result_is_not_persisted(
    choice: MissingRoleModelChoice,
) -> None:
    review, (_, model, repo), (tenant, project, user), _ = _setup()
    model.propose.return_value = (choice,)
    with pytest.raises(MissingRoleError, match="invalid_role_proposal"):
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
    repo.save_pending.assert_not_awaited()
    repo.accept_pending.assert_not_awaited()


@pytest.mark.parametrize("registered", [False, True])
async def test_empty_or_already_covered_suggestions_do_not_create_pending_rows(
    registered: bool,
) -> None:
    review, (_, model, repo), (tenant, project, user), evidence = _setup()
    if registered:
        repo.read_coverage.return_value = RoleCoverage(
            frozenset({evidence.revision_id}), frozenset({MissingRoleCode.QUALITY})
        )
    else:
        model.propose.return_value = ()
    assert (
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
        == ()
    )
    repo.save_pending.assert_not_awaited()


async def test_per_role_label_and_role_gap_are_project_specific() -> None:
    review, (source, model, _), (tenant, project, user), evidence = _setup()
    source.load.return_value = (
        ContractRoleExcerpt(evidence, "Se exige control del despliegue a producción."),
    )
    model.propose.return_value = (
        MissingRoleModelChoice(MissingRoleCode.RELEASE_GOVERNANCE, 1, "despliegue a producción"),
    )
    [draft] = await review.preview(
        tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.SOFTWARE
    )
    assert draft.label == role_label(MissingRoleCode.RELEASE_GOVERNANCE)
    assert draft.label != role_label(MissingRoleCode.SITE_SAFETY)


@pytest.mark.parametrize("size", [2, 5])
async def test_duplicate_or_oversized_model_response_is_not_saved(size: int) -> None:
    review, (_, model, repo), (tenant, project, user), _ = _setup()
    model.propose.return_value *= size
    with pytest.raises(MissingRoleError, match="invalid_role_proposal"):
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
    repo.save_pending.assert_not_awaited()


async def test_no_provider_call_if_every_eligible_role_is_registered() -> None:
    review, (_, model, repo), (tenant, project, user), evidence = _setup()
    repo.read_coverage.return_value = RoleCoverage(
        frozenset({evidence.revision_id}), frozenset(MissingRoleCode)
    )
    assert (
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
        == ()
    )
    model.propose.assert_not_awaited()


async def test_provider_error_never_saves_an_entry_or_exposes_its_diagnostics(
    caplog: pytest.LogCaptureFixture,
) -> None:
    review, (_, model, repo), (tenant, project, user), _ = _setup()
    model.propose.side_effect = RuntimeError("fragmento de diagnóstico sintético")
    with pytest.raises(MissingRoleError, match="proposal_provider_unavailable") as rejected:
        await review.preview(
            tenant_id=tenant, project_id=project, user_id=user, profile=ProjectRoleProfile.EPC
        )
    assert "diagnóstico" not in caplog.text + str(rejected.value)
    assert rejected.value.__suppress_context__
    repo.save_pending.assert_not_awaited()
    repo.accept_pending.assert_not_awaited()
