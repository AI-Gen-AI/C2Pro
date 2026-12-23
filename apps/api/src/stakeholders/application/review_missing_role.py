"""TS-JV1-ROLE-REVIEW-001: separate review and explicit acceptance of missing roles."""

from __future__ import annotations

from uuid import UUID, uuid4

from src.core.tenants.types import require_tenant_id
from src.stakeholders.application.role_contract_evidence import RoleContractSource
from src.stakeholders.domain.missing_role import (
    MissingRoleCode,
    MissingRoleError,
    ProjectRoleProfile,
    eligible_role_codes,
    phrase_supports_role,
)
from src.stakeholders.ports.missing_role_review import (
    AcceptedRoleProposal,
    MissingRoleProvider,
    ModelRoleExcerpt,
    PendingRoleProposal,
    RoleProposalRepository,
)


class RoleProposalReview:
    def __init__(
        self,
        source: RoleContractSource,
        provider: MissingRoleProvider,
        repository: RoleProposalRepository,
    ) -> None:
        self._source = source
        self._provider = provider
        self._repository = repository

    async def preview(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        user_id: UUID,
        profile: ProjectRoleProfile,
    ) -> tuple[PendingRoleProposal, ...]:
        tenant = require_tenant_id(tenant_id)
        if not await self._repository.may_edit(
            tenant_id=tenant, project_id=project_id, user_id=user_id
        ):
            raise MissingRoleError("edit_forbidden")
        excerpts = await self._source.load(tenant_id=tenant, project_id=project_id)
        revisions = frozenset(excerpt.locator.revision_id for excerpt in excerpts)
        coverage = await self._repository.read_coverage(tenant_id=tenant, project_id=project_id)
        if not revisions or coverage is None or coverage.reviewed_revisions != revisions:
            raise MissingRoleError("current_contract_roles_not_verified")
        eligible = eligible_role_codes(profile)
        wanted = eligible - coverage.registered_codes
        if not wanted:
            return ()
        try:
            choices = await self._provider.propose(
                profile=profile,
                allowed_codes=wanted,
                excerpts=tuple(
                    ModelRoleExcerpt(i, excerpt.sanitized_text)
                    for i, excerpt in enumerate(excerpts, 1)
                ),
            )
        except Exception:
            # Provider diagnostics can contain input or output text. Do not expose them.
            raise MissingRoleError("proposal_provider_unavailable") from None
        if len(choices) > len(MissingRoleCode):
            raise MissingRoleError("invalid_role_proposal")
        drafts: list[PendingRoleProposal] = []
        seen: set[MissingRoleCode] = set()
        for choice in choices:
            code = choice.code
            if code in coverage.registered_codes:
                continue
            if code not in wanted or code in seen or not 1 <= choice.excerpt_ref <= len(excerpts):
                raise MissingRoleError("invalid_role_proposal")
            excerpt = excerpts[choice.excerpt_ref - 1]
            if not phrase_supports_role(
                code, phrase=choice.supporting_phrase, source=excerpt.sanitized_text
            ):
                raise MissingRoleError("invalid_role_proposal")
            seen.add(code)
            drafts.append(PendingRoleProposal(id=uuid4(), code=code, locator=excerpt.locator))
        if not drafts:
            return ()
        return await self._repository.save_pending(
            tenant_id=tenant,
            project_id=project_id,
            user_id=user_id,
            reviewed_revisions=revisions,
            drafts=tuple(drafts),
        )

    async def accept(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        user_id: UUID,
        proposal_id: UUID,
    ) -> AcceptedRoleProposal:
        # The separate command takes no client-supplied name, reason, quote, role code or source.
        return await self._repository.accept_pending(
            tenant_id=require_tenant_id(tenant_id),
            project_id=project_id,
            user_id=user_id,
            proposal_id=proposal_id,
        )
