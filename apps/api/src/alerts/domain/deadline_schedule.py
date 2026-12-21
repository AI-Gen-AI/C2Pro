"""Conservative schedule proposals, not approved baselines or proof of compliance."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Literal
from uuid import UUID

from src.alerts.domain.contract_deadline import DeadlineStatus


class ScheduleProposal(StrEnum):
    VALIDATED = "validated_by_c2pro"
    AT_RISK = "at_risk_by_schedule"
    UNVALIDATED = "unvalidated"


DeadlineForecastStatus = Literal[DeadlineStatus.ON_TRACK, DeadlineStatus.AT_RISK]


def deadline_forecast_status(status: DeadlineStatus) -> DeadlineForecastStatus | None:
    if status == DeadlineStatus.ON_TRACK:
        return DeadlineStatus.ON_TRACK
    if status == DeadlineStatus.AT_RISK:
        return DeadlineStatus.AT_RISK
    return None


class DeadlineDisplayStatus(StrEnum):
    OVERDUE = "vencido_sin_confirmar"
    ON_TRACK = "on_track"
    AT_RISK = "at_risk"
    COMPLETED = "completed"
    VALIDATED = "validated_by_c2pro"
    SCHEDULE_RISK = "at_risk_by_schedule"
    UNVALIDATED = "unvalidated"


@dataclass(frozen=True, slots=True)
class ScheduleActivity:
    id: UUID
    name: str
    planned_date: date | None


@dataclass(frozen=True, slots=True)
class ScheduleMatch:
    activity_id: UUID
    activity_name: str
    planned_date: date
    confidence: float

    def as_payload(self) -> dict[str, str | float]:
        return {
            "activity_id": str(self.activity_id),
            "activity_name": self.activity_name,
            "planned_date": self.planned_date.isoformat(),
            "confidence": self.confidence,
        }


# Ignore generic obligation vocabulary, but do not conflate unrelated disciplines
# by stemming or translating. Keep stage numbers in names (e.g. Fase 1 / Fase 2).
_STOP = frozenset(
    [
        "a",
        "al",
        "and",
        "ante",
        "antes",
        "by",
        "con",
        "contract",
        "contractual",
        "contrato",
        "clause",
        "clausula",
        "date",
        "de",
        "del",
        "deadline",
        "debera",
        "desde",
        "dia",
        "dias",
        "due",
        "el",
        "en",
        "es",
        "fecha",
        "for",
        "hito",
        "is",
        "la",
        "las",
        "limite",
        "lo",
        "los",
        "milestone",
        "no",
        "of",
        "on",
        "or",
        "para",
        "plazo",
        "shall",
        "should",
        "the",
        "to",
        "un",
        "una",
        "will",
        "y",
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "setiembre",
        "octubre",
        "noviembre",
        "diciembre",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ]
)
_STAGE = re.compile(r"\b(?:fase|phase|etapa|stage|lote|lot|tramo|section)\s+(\d+|[ivx]+)\b")
_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ACCEPT = 0.68
_AMBIGUITY = 0.065


def _normalized(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c)
    )


def _tokens(value: str) -> frozenset[str]:
    return frozenset(re.findall(r"[^\W_]+", _ISO.sub(" ", value))) - _STOP


def _name_score(title: str, quote: str, activity: str) -> float:
    words = _tokens(activity)
    if not any(not word.isdigit() for word in words):
        return 0.0
    title_words, quote_words = _tokens(title), _tokens(quote)
    activity_stages = set(_STAGE.findall(activity))
    obligation_stages = set(_STAGE.findall(title)) or set(_STAGE.findall(quote))
    if activity_stages and obligation_stages and activity_stages.isdisjoint(obligation_stages):
        return 0.0
    title_matches = len(words & title_words)
    quote_matches = len(words & quote_words)
    dice = 2 * title_matches / (len(words) + len(title_words))
    # A clause sentence can be long; require all of a multi-word activity name
    # to be present in the literal citation before allowing a quote-only match.
    quote_score = 0.90 if words <= quote_words and len(words) > 1 else 0.0
    if quote_matches == 1 and len(words) == 1 and title_matches == 0:
        # Single generic words seen only in prose are not enough to validate.
        return 0.0
    return max(dice, quote_score)


def match_schedule_activity(
    title: str,
    quote: str,
    due: date | None,
    activities: Iterable[ScheduleActivity],
) -> ScheduleMatch | None:
    """Rank by lexical similarity (85%) and absolute date proximity (15%).

    A 90-day distance caps the date penalty, so a clear late match is still a
    risk signal. A near tie is not resolved by an ID; an equally plausible
    candidate with an unknown finish can also prevent a confident proposal.
    Confidence is a deterministic score, not a probability.
    """
    if due is None:
        return None
    title, quote = _normalized(title), _normalized(quote)
    dated: list[tuple[float, ScheduleActivity, date]] = []
    undated_max = 0.0
    for activity in activities:
        name_score = _name_score(title, quote, _normalized(activity.name))
        if name_score < 0.65:
            continue
        if activity.planned_date is None:
            undated_max = max(undated_max, 0.85 * name_score + 0.15)
            continue
        distance = abs((activity.planned_date - due).days)
        score = 0.85 * name_score + 0.15 * max(0.0, 1 - distance / 90)
        dated.append((score, activity, activity.planned_date))
    if not dated:
        return None
    dated.sort(key=lambda candidate: (-candidate[0], candidate[1].id))
    score, best, planned = dated[0]
    runner_up = max(undated_max, dated[1][0] if len(dated) > 1 else 0.0)
    if score < _ACCEPT or score - runner_up < _AMBIGUITY:
        return None
    return ScheduleMatch(best.id, best.name, planned, round(score, 4))


def deadline_is_overdue(due: date | None, as_of: date) -> bool:
    # A date-only obligation is due today until the calendar date has passed.
    return due is not None and due < as_of


def accepts_schedule_proposal(due: date | None, as_of: date) -> bool:
    return due is not None and not deadline_is_overdue(due, as_of)


def schedule_proposal(due: date | None, as_of: date, planned: date | None) -> ScheduleProposal:
    if due is None or not accepts_schedule_proposal(due, as_of) or planned is None:
        return ScheduleProposal.UNVALIDATED
    if planned <= due:
        return ScheduleProposal.VALIDATED
    return ScheduleProposal.AT_RISK


def deadline_display_status(
    due: date | None,
    as_of: date,
    status: DeadlineStatus,
    proposal: ScheduleProposal,
) -> DeadlineDisplayStatus:
    if status == DeadlineStatus.COMPLETED:
        return DeadlineDisplayStatus.COMPLETED
    if deadline_is_overdue(due, as_of):
        return DeadlineDisplayStatus.OVERDUE
    if status != DeadlineStatus.UNCONFIRMED:
        return DeadlineDisplayStatus(status.value)
    return (
        DeadlineDisplayStatus(proposal.value)
        if due is not None
        else DeadlineDisplayStatus.UNVALIDATED
    )
