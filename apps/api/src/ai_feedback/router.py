"""API router for the AI Feedback context."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException
from starlette import status

from src.core.security import get_current_tenant_id, get_current_user_id

from .schemas import AIFeedbackCreate, AIFeedbackResponse
from .service import (
    AIFeedbackService,
    InvalidFeedbackError,
    TraceNotFoundError,
    get_feedback_service,
)

logger = structlog.get_logger()
router = APIRouter(prefix="/ai/feedback", tags=["AI Feedback"])


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=AIFeedbackResponse)
async def submit_ai_feedback(
    feedback_data: AIFeedbackCreate,
    _user_id: Annotated[UUID, Depends(get_current_user_id)],
    tenant_id: Annotated[UUID, Depends(get_current_tenant_id)],
    feedback_service: Annotated[AIFeedbackService, Depends(get_feedback_service)],
) -> AIFeedbackResponse:
    """Accept feedback for an AI trace owned by the authenticated tenant."""
    try:
        await feedback_service.submit_feedback(feedback_data, tenant_id=tenant_id)
    except InvalidFeedbackError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unsupported feedback fields",
        ) from None
    except TraceNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trace not found") from None
    except Exception:  # noqa: BLE001 - provider/DB diagnostics must not reach callers
        logger.warning("ai_feedback_submission_failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to submit feedback",
        ) from None
    return AIFeedbackResponse()
