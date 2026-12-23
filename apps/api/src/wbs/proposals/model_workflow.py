"""Run a billable model preview outside DB transactions, then bind human decisions to it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.core.ai.legacy_ai_reservation_store import LegacyAIBudgetExceeded, LegacyAIReservationError
from src.core.database import get_session_with_tenant
from src.temporal.adapters.persistence.models import ProjectEventORM
from src.temporal.adapters.persistence.project_event_repository import (
    SqlAlchemyProjectEventRepository,
)
from src.temporal.domain.project_event import ProjectEvent
from src.wbs.adapters.persistence.governance_models import WBSChangeSetORM
from src.wbs.adapters.persistence.governance_repository import Actor
from src.wbs.application.governed_change_service import WBSGovernanceForbiddenError
from src.wbs.domain.governance import can_author
from src.wbs.intelligence.reviewer.model_port import LiveModelExecutionBlocked
from src.wbs.proposals.contracts import (
    ProposalContext,
    ProposalRejected,
    WBSInitialProposal,
    WBSProposedNode,
    validate_proposal,
)
from src.wbs.proposals.model import ModelProposalProvider
from src.wbs.proposals.service import InitialProposalService, ProposalConflict

_EVENT = "wbs.proposal.previewed"


class WBSModelNodeDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ref: str = Field(pattern=r"^n[1-9][0-9]{0,2}$")
    decision: Literal["accept", "edit", "discard"]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None = None

    @model_validator(mode="after")
    def requires_edit(self) -> WBSModelNodeDecision:
        if (self.name is not None) != (self.decision == "edit"):
            raise ValueError("only edit takes a new name")
        return self


def _human(actor: Actor) -> None:
    if not can_author(actor.kind, actor.role):
        raise WBSGovernanceForbiddenError("Only a human user or admin can review a WBS proposal")


def _select_nodes(proposal: WBSInitialProposal, decisions: list[WBSModelNodeDecision]) -> tuple[WBSProposedNode, ...]:
    by_ref = {decision.ref: decision for decision in decisions}
    if len(by_ref) != len(decisions) or by_ref.keys() != {node.ref for node in proposal.nodes}:
        raise ProposalConflict("WBS_PROPOSAL_EXPLICIT_DECISIONS_REQUIRED")
    nodes = []
    for node in proposal.nodes:
        choice = by_ref[node.ref]
        if choice.decision == "discard":
            continue
        if node.parent_ref and by_ref[node.parent_ref].decision == "discard":
            raise ProposalConflict("WBS_PROPOSAL_DISCARDED_PARENT")
        nodes.append(node if choice.name is None else node.model_copy(update={"name": choice.name}))
    if not nodes:
        raise ProposalConflict("WBS_PROPOSAL_EMPTY_SELECTION")
    return tuple(nodes)


async def preview_model(*, tenant: UUID, project: UUID, actor: Actor, profile: str | None,
                        request_id: UUID) -> tuple[WBSInitialProposal, str]:
    _human(actor)
    preview_id = _preview_id(tenant, project, actor, request_id)
    if not settings.wbs_live_model_enabled:
        raise ProposalConflict("WBS_PROPOSAL_PROVIDER_UNAVAILABLE")
    async with get_session_with_tenant(tenant) as db:
        context = await InitialProposalService(db).approved_context(tenant=tenant, project=project, profile=profile, lock=False)
        prior = await _preview_event(db, tenant=tenant, project=project, preview_id=preview_id)
        if prior is not None:
            return _bound_prior(prior, actor, context)
    # No transaction or project lock crosses the vendor call. The gateway reserves and accounts separately.
    try:
        proposal = await ModelProposalProvider(preview_id).propose(context)
        validate_proposal(proposal, context)
    except ProposalRejected as exc:
        raise ProposalConflict(str(exc)) from exc
    except LiveModelExecutionBlocked:
        raise ProposalConflict("WBS_PROPOSAL_PROVIDER_UNAVAILABLE") from None
    except LegacyAIBudgetExceeded:
        raise ProposalConflict("WBS_PROPOSAL_BUDGET_UNAVAILABLE") from None
    except LegacyAIReservationError:
        raise ProposalConflict("WBS_PROPOSAL_MODEL_REQUEST_UNAVAILABLE") from None
    except Exception:
        # Provider/anonymizer errors may include text; do not put it in a client response or log.
        raise ProposalConflict("WBS_PROPOSAL_MODEL_UNAVAILABLE") from None
    digest = proposal.digest(context)
    async with get_session_with_tenant(tenant) as db:
        current = await InitialProposalService(db).approved_context(tenant=tenant, project=project, profile=profile, lock=False)
        if proposal.digest(current) != digest:
            raise ProposalConflict("WBS_PROPOSAL_STALE")
        now = datetime.now(UTC).replace(tzinfo=None)
        await SqlAlchemyProjectEventRepository(db).append(ProjectEvent(
            event_id=preview_id, tenant_id=tenant, project_id=project, event_type=_EVENT, actor=f"user:{actor.user_id}",
            created_at=now, occurred_at=now, payload={"proposal": proposal.model_dump(mode="json"), "digest": digest},
        ))
    return proposal, digest


def _preview_id(tenant: UUID, project: UUID, actor: Actor, request_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"c2pro:wbs-preview:v1:{tenant}:{project}:{actor.user_id}:{request_id}")


async def _preview_event(db: AsyncSession, *, tenant: UUID, project: UUID, preview_id: UUID) -> ProjectEventORM | None:
    return cast(ProjectEventORM | None, await db.scalar(select(ProjectEventORM).where(
        ProjectEventORM.event_id == preview_id, ProjectEventORM.project_id == project,
        ProjectEventORM.tenant_id == tenant, ProjectEventORM.event_type == _EVENT,
    )))


def _bound_prior(prior: ProjectEventORM, actor: Actor, context: ProposalContext) -> tuple[WBSInitialProposal, str]:
    if prior.actor != f"user:{actor.user_id}":
        raise ProposalConflict("WBS_PROPOSAL_PREVIEW_UNAVAILABLE")
    try:
        proposal = WBSInitialProposal.model_validate(prior.payload["proposal"])
        validate_proposal(proposal, context)
        digest = proposal.digest(context)
        if digest == prior.payload["digest"] and proposal.provider == "model":
            return proposal, digest
    except (KeyError, ValidationError, ProposalRejected):
        pass
    raise ProposalConflict("WBS_PROPOSAL_STALE")


async def stage_model(
    service: InitialProposalService, *, tenant: UUID, project: UUID, actor: Actor, profile: str,
    request_id: UUID, expected_digest: str, title: str, decisions: list[WBSModelNodeDecision],
) -> tuple[UUID, int]:
    _human(actor)
    db = service.session
    preview_id = _preview_id(tenant, project, actor, request_id)
    context = await service.approved_context(tenant=tenant, project=project, profile=profile, lock=True)
    prior = await _preview_event(db, tenant=tenant, project=project, preview_id=preview_id)
    if prior is None:
        raise ProposalConflict("WBS_PROPOSAL_PREVIEW_UNAVAILABLE")
    proposal, digest = _bound_prior(prior, actor, context)
    if digest != expected_digest:
        raise ProposalConflict("WBS_PROPOSAL_STALE")
    # The project lock orders this with other staging requests. One preview produces at most one draft.
    already = await db.scalar(select(WBSChangeSetORM.id).where(
        WBSChangeSetORM.tenant_id == tenant, WBSChangeSetORM.project_id == project,
        WBSChangeSetORM.evidence_refs.contains([f"wbs-model-preview:{preview_id}"]),
    ).limit(1))
    if already is not None:
        raise ProposalConflict("WBS_PROPOSAL_ALREADY_STAGED")
    reviewed = proposal.model_copy(update={"nodes": _select_nodes(proposal, decisions)})
    try:
        validate_proposal(reviewed, context)
    except ProposalRejected as exc:
        raise ProposalConflict(str(exc)) from exc
    return await service.stage_reviewed(tenant=tenant, project=project, actor=actor, proposal=reviewed,
                                        digest=digest, title=title, model_preview_id=preview_id)
