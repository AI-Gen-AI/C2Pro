"""First WBS proposal preview and explicit human staging. No approval surface."""

from collections.abc import AsyncIterator
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.config import settings
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session_with_tenant
from src.core.tenants.types import require_tenant_id
from src.wbs.adapters.http.governed_change_router import _actor
from src.wbs.application.governed_change_service import (
    WBSGovernanceForbiddenError,
    WBSGovernedChangeService,
)
from src.wbs.domain.governance import can_author
from src.wbs.proposals.contracts import WBSInitialProposal
from src.wbs.proposals.model_workflow import WBSModelNodeDecision, preview_model, stage_model
from src.wbs.proposals.service import InitialProposalService

router = APIRouter(prefix="/projects/{project_id}/wbs-proposals", tags=["WBS proposals"])


class WBSProposalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["deterministic", "model"]
    profile: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,40}$")
    request_id: UUID | None = None

    @model_validator(mode="after")
    def require_request_id(self) -> "WBSProposalPreviewRequest":
        if (self.request_id is not None) != (self.provider == "model"):
            raise ValueError("a model preview requires a request ID; deterministic previews do not use it")
        return self


class WBSProposalCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    title: str = Field(min_length=1, max_length=300)


class WBSModelCandidateRequest(WBSProposalCandidateRequest):
    request_id: UUID
    decisions: list[WBSModelNodeDecision] = Field(min_length=1, max_length=80)


class WBSProposalProvidersResponse(BaseModel):
    providers: list[Literal["deterministic", "model"]]


class WBSProposalPreviewResponse(BaseModel):
    proposal: WBSInitialProposal
    digest: str


class WBSProposalCandidateResponse(BaseModel):
    change_set_id: UUID
    revision: int
    status: Literal["DRAFT"] = "DRAFT"


async def get_proposal_service(user: User = Depends(get_current_user)) -> AsyncIterator[InitialProposalService]:
    async with get_session_with_tenant(user.tenant_id) as db:
        yield InitialProposalService(db)


async def preview_deterministic(user: User, project_id: UUID, profile: str | None) -> tuple[WBSInitialProposal, str]:
    tenant = require_tenant_id(user.tenant_id)
    async with get_session_with_tenant(tenant) as db:
        return await InitialProposalService(db).preview(tenant=tenant, project=project_id, actor=_actor(user),
                                                       provider="deterministic", profile=profile)


@router.get("/providers", response_model=WBSProposalProvidersResponse)
async def wbs_proposal_providers(
    project_id: UUID,
    user: User = Depends(get_current_user),
    service: InitialProposalService = Depends(get_proposal_service),
) -> WBSProposalProvidersResponse:
    actor = _actor(user)
    if not can_author(actor.kind, actor.role):
        raise WBSGovernanceForbiddenError("Only a human user or admin can request a WBS proposal")
    await WBSGovernedChangeService(service.session).get_max_wbs_levels(project_id, require_tenant_id(user.tenant_id))
    providers: list[Literal["deterministic", "model"]] = ["deterministic"]
    if settings.wbs_live_model_enabled and settings.anthropic_api_key:
        providers.append("model")
    return WBSProposalProvidersResponse(providers=providers)


@router.post("/preview", response_model=WBSProposalPreviewResponse)
async def preview_initial_wbs(
    project_id: UUID,
    body: WBSProposalPreviewRequest,
    user: User = Depends(get_current_user),
) -> WBSProposalPreviewResponse:
    if body.provider == "model":
        assert body.request_id is not None
        proposal, digest = await preview_model(tenant=require_tenant_id(user.tenant_id), project=project_id,
                                               actor=_actor(user), profile=body.profile, request_id=body.request_id)
        return WBSProposalPreviewResponse(proposal=proposal, digest=digest)
    proposal, digest = await preview_deterministic(user, project_id, body.profile)
    return WBSProposalPreviewResponse(proposal=proposal, digest=digest)


@router.post("/candidates", response_model=WBSProposalCandidateResponse, status_code=status.HTTP_201_CREATED)
async def create_wbs_from_deterministic_proposal(
    project_id: UUID,
    body: WBSProposalCandidateRequest,
    user: User = Depends(get_current_user),
    service: InitialProposalService = Depends(get_proposal_service),
) -> WBSProposalCandidateResponse:
    change_set_id, revision = await service.stage_deterministic(
        tenant=require_tenant_id(user.tenant_id), project=project_id, actor=_actor(user), profile=body.profile,
        expected_digest=body.expected_digest, title=body.title,
    )
    return WBSProposalCandidateResponse(change_set_id=change_set_id, revision=revision)


@router.post("/model-candidates", response_model=WBSProposalCandidateResponse, status_code=status.HTTP_201_CREATED)
async def create_wbs_from_model_proposal(
    project_id: UUID,
    body: WBSModelCandidateRequest,
    user: User = Depends(get_current_user),
    service: InitialProposalService = Depends(get_proposal_service),
) -> WBSProposalCandidateResponse:
    change_set_id, revision = await stage_model(
        service, tenant=require_tenant_id(user.tenant_id), project=project_id, actor=_actor(user), profile=body.profile,
        request_id=body.request_id, expected_digest=body.expected_digest, title=body.title, decisions=body.decisions,
    )
    return WBSProposalCandidateResponse(change_set_id=change_set_id, revision=revision)
