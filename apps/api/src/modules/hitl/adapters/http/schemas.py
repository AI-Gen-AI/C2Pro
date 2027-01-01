"""Pydantic request/response schemas for HITL endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus


class RouteForReviewRequest(BaseModel):
    item_id: UUID
    item_type: str = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)
    impact_level: ImpactLevel
    item_data: dict[str, Any] = Field(default_factory=dict)


class ApproveRequest(BaseModel):
    """SECURITY (EPIC-OPS-DOCFLOW Stream C): reviewer identity is never
    accepted from the client — it is derived server-side from the
    authenticated session (Depends(get_current_user)). A client-supplied
    reviewer field here would let any authenticated user forge a review as
    another user, corrupting the HITL audit trail. Do not add a reviewer
    identity field back.

    C2PRO #714: ``row_id`` pins the decision to the EXACT review row the
    reviewer saw (ReviewItemResponse.row_id). item_id is a business key a
    replacement review for a newer candidate shares; without the row, a
    decision from a stale screen would land on a review the human never saw.
    A pinned row that is no longer awaiting a decision fails closed."""

    row_id: UUID | None = None


class RejectRequest(BaseModel):
    """See ApproveRequest docstring: reviewer identity is server-derived,
    never client-supplied; ``row_id`` pins the exact review row."""

    reason: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Why the reviewer rejects the item. Required: a rejection without a reason is not auditable.",
    )
    row_id: UUID | None = None

    @field_validator("reason")
    @classmethod
    def _reason_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A rejection requires a reason.")
        return value


class ReviewItemResponse(BaseModel):
    item_id: UUID
    item_type: str
    current_status: ReviewStatus
    confidence: float
    impact_level: ImpactLevel
    approved_by: str | None = None
    approved_at: datetime | None = None
    sla_due_date: datetime
    created_at: datetime
    item_data: dict[str, Any] = {}
    # C2PRO P0b HITL approve/resume + review UX hotfix: the review ROW's own
    # persistent identity (ReviewItemORM.id), distinct from item_id -- a
    # business identifier that is NOT guaranteed unique (review_type=
    # "analysis_critique" sets it to document_id; a document can legitimately
    # have had more than one review row over time). Clients that need to act
    # on ONE EXACT row (approve/reject) should target row_id when present.
    row_id: UUID | None = None
    # True when this review is gated by a resumable LangGraph workflow
    # (carries a real thread_id) -- approving it resumes that workflow
    # rather than only flipping a status flag.
    resumable: bool = False
    # C2PRO #714: False while a graph-gated review still waits for its exact
    # analysis candidate to be persisted and bound. Clients must not offer a
    # decision then; the backend refuses one regardless (fail closed).
    decision_ready: bool = True
    # N4 coverage eligibility only; other authorization/trust gates still apply.
    approvable: bool | None = None
    # ADR-032: "structured_source" when the review gates a Budget/Schedule trust candidate. Such a
    # review is decided ONLY through POST /structured-source-trust/decisions (the legacy approve/
    # reject routes answer 409); ``candidate_binding`` is the exact id/version/hash to decide.
    trust_kind: Literal["structured_source"] | None = None
    candidate_binding: dict[str, Any] | None = None
    health_use: dict[str, Any] | None = None

    class Config:
        from_attributes = True


class ReviewQueueResponse(BaseModel):
    items: list[ReviewItemResponse]
    total: int


# TASK-BCK-024: Resume workflow after HITL approval/rejection


class ResumeWorkflowRequest(BaseModel):
    """
    Request to resume workflow after HITL decision.

    After a human reviewer makes a decision on a pending review item,
    this endpoint resumes the LangGraph workflow with the decision.

    - **approve**: Workflow resumes from interrupt point with approved status
    - **reject**: Workflow terminates gracefully with rejection reason
    """

    decision: Literal["approve", "reject"] = Field(
        ...,
        description="The reviewer's decision: 'approve' to resume workflow, 'reject' to terminate",
        examples=["approve", "reject"],
    )
    feedback: str = Field(
        "",
        max_length=5000,
        description="Optional feedback or reason for the decision (required for rejections)",
        examples=["Approved - clause looks correct", "Rejected - clause needs revision"],
    )

    @model_validator(mode="after")
    def _rejection_requires_feedback(self) -> ResumeWorkflowRequest:
        # The description has always said "required for rejections"; the schema now enforces it, so
        # the resume route cannot be used to reject without the reason the queue route demands.
        if self.decision == "reject" and not self.feedback.strip():
            raise ValueError("A rejection requires feedback explaining the reason.")
        return self


class ResumeWorkflowResponse(BaseModel):
    """
    Response from workflow resumption.

    Returns the outcome of the resume operation including the final status.
    """

    review_id: UUID = Field(..., description="The ID of the review item that was processed")
    status: str = Field(
        ...,
        description="Result status: 'resumed' (approved), 'rejected' (terminated), or 'terminated_with_errors'",
        examples=["resumed", "rejected"],
    )
    message: str = Field(
        ...,
        description="Human-readable message describing the outcome",
    )
