"""First WBS proposal preview and explicit human staging. No approval surface."""

from collections.abc import AsyncIterator
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session_with_tenant
from src.core.tenants.types import require_tenant_id
from src.wbs.adapters.http.governed_change_router import _actor
from src.wbs.proposals.contracts import WBSInitialProposal
from src.wbs.proposals.service import InitialProposalService

router = APIRouter(prefix="/projects/{project_id}/wbs-proposals", tags=["WBS proposals"])


class WBSProposalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["deterministic", "model"]
    profile: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,40}$")


class WBSProposalCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    title: str = Field(min_length=1, max_length=300)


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


@router.post("/preview", response_model=WBSProposalPreviewResponse)
async def preview_initial_wbs(
    project_id: UUID,
    body: WBSProposalPreviewRequest,
    user: User = Depends(get_current_user),
    service: InitialProposalService = Depends(get_proposal_service),
) -> WBSProposalPreviewResponse:
    proposal, digest = await service.preview(tenant=require_tenant_id(user.tenant_id), project=project_id,
                                             actor=_actor(user), provider=body.provider, profile=body.profile)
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
