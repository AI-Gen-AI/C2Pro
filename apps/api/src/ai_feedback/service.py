"""Tenant-scoped forwarding of numeric feedback to LangSmith."""
from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.concurrency import run_in_threadpool

from src.core.ai.langsmith_client import LangSmithClient
from src.core.ai.usage_logger import AIUsageLogger

if TYPE_CHECKING:
    from uuid import UUID

    from .schemas import AIFeedbackCreate


FEEDBACK_KEYS = frozenset({"user_feedback", "user_rating", "correction"})


class InvalidFeedbackError(Exception):
    """Feedback contains a field not approved for external forwarding."""


class TraceNotFoundError(Exception):
    """No usage record binds this trace to the request tenant."""


class AIFeedbackService:
    """Forward only tenant-owned scores and approved keys, never user text."""

    def __init__(self) -> None:
        self.usage_logger = AIUsageLogger()

    async def submit_feedback(self, feedback: AIFeedbackCreate, *, tenant_id: UUID) -> None:
        if feedback.key not in FEEDBACK_KEYS or feedback.comment is not None:
            raise InvalidFeedbackError
        if not await self.usage_logger.tenant_owns_trace(
            tenant_id=tenant_id, trace_id=feedback.trace_id
        ):
            raise TraceNotFoundError

        client = LangSmithClient()
        if client.enabled:
            await run_in_threadpool(
                client.create_feedback,
                run_id=feedback.trace_id,
                key=feedback.key,
                score=feedback.score,
            )


def get_feedback_service() -> AIFeedbackService:
    """Build the feedback service without initializing an external client."""
    return AIFeedbackService()
