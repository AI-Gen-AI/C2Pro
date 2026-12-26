"""A provider can suggest a tree; it has no mutation or approval interface."""

from __future__ import annotations

from collections.abc import Sequence
from hashlib import sha256
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.health.domain.b10 import RevisionEvidence
from src.wbs.domain.digest import canonical_json

MAX_PROPOSAL_NODES = 200
PROPOSAL_SCHEMA = "wbs-initial-proposal/v1"


class _Value(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WBSProposalOrigin(_Value):
    family: Literal["schedule", "budget"]
    document_id: UUID
    revision_id: UUID
    locator: str


class SourceRow(_Value):
    origin: WBSProposalOrigin
    label: str


class ProposalContext(_Value):
    tenant_id: UUID
    project_id: UUID
    profile: str
    max_levels: int = Field(ge=1, le=5)
    rows: tuple[SourceRow, ...]


class WBSProposedNode(_Value):
    ref: str = Field(min_length=1, max_length=80)
    parent_ref: str | None = None
    name: str = Field(min_length=1, max_length=255)
    work_package: bool
    rationale: str = Field(min_length=1, max_length=1000)
    origins: tuple[WBSProposalOrigin, ...] = Field(min_length=1)


class WBSInitialProposal(_Value):
    provider: Literal["deterministic", "model"]
    profile: str
    nodes: tuple[WBSProposedNode, ...] = Field(min_length=1, max_length=MAX_PROPOSAL_NODES)

    def digest(self, context: ProposalContext, *, receipts: Sequence[RevisionEvidence] = ()) -> str:
        payload: dict[str, Any] = {
            "schema": PROPOSAL_SCHEMA,
            "context": context.model_dump(mode="json"),
            "proposal": self.model_dump(mode="json"),
        }
        if receipts:
            payload["approved_source_receipts"] = [receipt.model_dump(mode="json") for receipt in receipts]
        return "sha256:" + sha256(canonical_json(payload)).hexdigest()


class ProposalRejected(ValueError):
    """Missing, ambiguous or invalid proposal inputs. Never silently drop them."""


class ProposalProvider(Protocol):
    async def propose(self, context: ProposalContext) -> WBSInitialProposal: ...


def validate_proposal(proposal: WBSInitialProposal, context: ProposalContext) -> None:
    if proposal.profile != context.profile:
        raise ProposalRejected("WBS_PROPOSAL_PROFILE_MISMATCH")
    depth: dict[str, int] = {}
    parent_refs = {n.parent_ref for n in proposal.nodes if n.parent_ref is not None}
    allowed = {row.origin for row in context.rows}
    for node in proposal.nodes:
        if node.ref in depth or (node.parent_ref is not None and node.parent_ref not in depth):
            raise ProposalRejected("WBS_PROPOSAL_INVALID_HIERARCHY")
        if node.work_package == (node.ref in parent_refs):
            raise ProposalRejected("WBS_PROPOSAL_INVALID_WORK_PACKAGE")
        if not set(node.origins) <= allowed:
            raise ProposalRejected("WBS_PROPOSAL_UNVERIFIED_ORIGIN")
        level = 1 if node.parent_ref is None else depth[node.parent_ref] + 1
        if level > context.max_levels:
            raise ProposalRejected("WBS_PROPOSAL_DEPTH_LIMIT")
        depth[node.ref] = level
