"""Additive A26/A18 dashboard contract; null is never a numeric score."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.evidence.domain.models import Dimension

DIMENSIONS = tuple(d.value for d in Dimension)
Reason = Literal[
    "PENDING_APPROVAL", "COVERAGE_GAPS", "INSUFFICIENT_EVIDENCE",
    "EVALUATION_PENDING", "CALIBRATION_PENDING",
]


class ExposurePair(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    validated: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    projected: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    pending_reason: Reason | None = None


class ExposureDimension(ExposurePair):
    dimension: Dimension


class ExposureSummary(ExposurePair):
    sub_scores: list[ExposureDimension] = Field(min_length=6, max_length=6)
