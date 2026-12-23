"""Read sealed inputs and stage an explicitly reviewed preview as a governed DRAFT."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import C2ProException
from src.health.adapters.b10_source_receipts import (
    UseReceipt,
    contract_receipt,
    read_health_source_receipts,
)
from src.health.domain.source_approval import ContractedBudgetUse, ScheduleBaselineUse
from src.projects.adapters.persistence.models import ProjectORM
from src.wbs.adapters.persistence.governance_repository import Actor, WBSGovernanceRepository
from src.wbs.application.governed_change_service import (
    AddNode,
    NodeSpec,
    WBSGovernanceForbiddenError,
    WBSGovernedChangeService,
    WBSProjectNotFoundError,
)
from src.wbs.domain.governance import (
    AuthorityState,
    ChangeSetOrigin,
    ControlLevel,
    EntryMode,
    can_author,
)
from src.wbs.proposals.contracts import (
    ProposalContext,
    ProposalProvider,
    ProposalRejected,
    SourceRow,
    WBSInitialProposal,
    WBSProposalOrigin,
    WBSProposedNode,
    validate_proposal,
)
from src.wbs.proposals.deterministic import DeterministicProposalProvider


class ProposalConflict(C2ProException):
    def __init__(self, code: str) -> None:
        super().__init__(message="No se puede preparar la propuesta de WBS.", code=code, status_code=409)


def _select(receipts: tuple[UseReceipt, ...], role: str) -> UseReceipt:
    matches = [r for r in receipts if r.source.health_use is not None and r.source.health_use.role == role]
    if not matches:
        raise ProposalConflict("WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED")
    if len(matches) != 1:
        raise ProposalConflict("WBS_PROPOSAL_AMBIGUOUS_SOURCE")
    return matches[0]


class InitialProposalService:
    def __init__(self, session: AsyncSession, providers: Mapping[str, ProposalProvider] | None = None) -> None:
        self.session = session
        self.providers = {"deterministic": DeterministicProposalProvider()} if providers is None else providers

    async def approved_context(
        self, *, tenant: UUID, project: UUID, profile: str | None, lock: bool,
    ) -> ProposalContext:
        query = select(ProjectORM.project_type, ProjectORM.wbs_max_levels).where(
            ProjectORM.id == project, ProjectORM.tenant_id == tenant,
        )
        selection = (await self.session.execute(query.with_for_update() if lock else query)).one_or_none()
        if selection is None:
            raise WBSProjectNotFoundError(project)
        project_type, max_levels = selection
        if profile is None:
            if project_type not in {"epc", "construction"}:
                # Legacy project types do not identify software reliably.
                raise ProposalConflict("WBS_PROPOSAL_PROFILE_REQUIRED")
            profile = "epc"
        authority = await WBSGovernanceRepository(self.session).authority(project, tenant)
        if authority.state is AuthorityState.APPROVED_BASELINE:
            raise ProposalConflict("WBS_PROPOSAL_BASELINE_EXISTS")
        cutoff = datetime.now(UTC)
        receipts = await read_health_source_receipts(self.session, tenant, project, cutoff)
        schedule = _select(receipts, "schedule_baseline")
        budget = _select(receipts, "budget_contracted")
        schedule_use = schedule.source.health_use
        budget_use = budget.source.health_use
        assert isinstance(schedule_use, ScheduleBaselineUse) and isinstance(budget_use, ContractedBudgetUse)
        contract = await contract_receipt(self.session, tenant, project, budget_use.contract_revision_id, cutoff)
        if contract is None:
            raise ProposalConflict("WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED")
        rows = [
            SourceRow(
                origin=WBSProposalOrigin(family="schedule", document_id=schedule.document_id,
                              revision_id=schedule.evidence.revision_id, locator=row.locator),
                label=row.key,
            )
            for row in schedule.source.health_schedule_rows if row.basis == "reference"
        ]
        for row in budget.source.health_budget_rows:
            label = (row.description or "").strip()
            if not label or label.casefold() == row.item_code.strip().casefold():
                # An approved identifier is not evidence of executable scope. Fail before preview or draft.
                raise ProposalConflict("WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE")
            rows.append(SourceRow(
                origin=WBSProposalOrigin(family="budget", document_id=budget.document_id,
                              revision_id=budget.evidence.revision_id, locator=row.locator),
                label=label,
            ))
        rows.sort(key=lambda row: (row.origin.family, row.origin.locator, row.label))
        return ProposalContext(tenant_id=tenant, project_id=project, profile=profile, max_levels=max_levels, rows=tuple(rows))

    async def preview(
        self, *, tenant: UUID, project: UUID, actor: Actor, provider: str, profile: str | None, lock: bool = False,
    ) -> tuple[WBSInitialProposal, str]:
        if not can_author(actor.kind, actor.role):
            raise WBSGovernanceForbiddenError("Only a human user or admin can request a WBS proposal")
        implementation = self.providers.get(provider)
        if implementation is None:
            raise ProposalConflict("WBS_PROPOSAL_PROVIDER_UNAVAILABLE")
        context = await self.approved_context(tenant=tenant, project=project, profile=profile, lock=lock)
        try:
            proposal = await implementation.propose(context)
            validate_proposal(proposal, context)
        except ProposalRejected as exc:
            raise ProposalConflict(str(exc)) from exc
        if proposal.provider != provider:
            raise ProposalConflict("WBS_PROPOSAL_PROVIDER_MISMATCH")
        return proposal, proposal.digest(context)

    async def stage_deterministic(
        self, *, tenant: UUID, project: UUID, actor: Actor, profile: str, expected_digest: str, title: str,
    ) -> tuple[UUID, int]:
        # The same preview must still be current. This path never calls a model or accepts supplied tree contents.
        proposal, digest = await self.preview(
            tenant=tenant, project=project, actor=actor, provider="deterministic", profile=profile, lock=True,
        )
        if digest != expected_digest:
            raise ProposalConflict("WBS_PROPOSAL_STALE")
        return await self.stage_reviewed(
            tenant=tenant, project=project, actor=actor, proposal=proposal, digest=digest, title=title,
        )

    async def stage_reviewed(
        self, *, tenant: UUID, project: UUID, actor: Actor, proposal: WBSInitialProposal, digest: str,
        title: str, model_preview_id: UUID | None = None,
    ) -> tuple[UUID, int]:
        governed = WBSGovernedChangeService(self.session)
        refs = [f"wbs-initial-proposal:{digest}"]
        if model_preview_id is not None:
            refs.append(f"wbs-model-preview:{model_preview_id}")
        candidate = await governed.create_change_set(
            project_id=project, tenant_id=tenant, actor=actor, title=title, entry_mode=EntryMode.GENERATE,
            origin=ChangeSetOrigin.AI if proposal.provider == "model" else ChangeSetOrigin.MANUAL,
            evidence_refs=refs + sorted({
                f"{origin.family}:{origin.document_id}:{origin.revision_id}"
                for node in proposal.nodes for origin in node.origins
            }),
        )
        index = {node.ref: i for i, node in enumerate(proposal.nodes)}

        def step(node: WBSProposedNode) -> Callable[[Sequence[UUID]], tuple[AddNode, Mapping[str, object]]]:
            def build(minted: Sequence[UUID]) -> tuple[AddNode, Mapping[str, object]]:
                parent_id = None if node.parent_ref is None else minted[index[node.parent_ref]]
                spec = NodeSpec(name=node.name, code=str(index[node.ref] + 1),
                                control_level=ControlLevel.WORK_PACKAGE if node.work_package else ControlLevel.NONE)
                return AddNode(spec=spec, parent_id=parent_id), {
                    "provider": proposal.provider, "profile": proposal.profile, "digest": digest,
                    "ref": node.ref, "rationale": node.rationale,
                    **({"label": "propuesto por C2Pro", "preview_id": str(model_preview_id)}
                       if model_preview_id is not None else {}),
                    "origins": [origin.model_dump(mode="json") for origin in node.origins],
                }
            return build

        result = await governed.execute_add_sequence(
            project_id=project, tenant_id=tenant, actor=actor, change_set_id=candidate.id,
            expected_revision=candidate.revision, steps=[step(node) for node in proposal.nodes],
            provenance_key="proposal",
        )
        return candidate.id, result.revision
