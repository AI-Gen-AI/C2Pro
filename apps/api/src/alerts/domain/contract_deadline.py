"""Contractual time obligations. No implicit clock or inferred relative dates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID, uuid5

from src.alerts.domain.enums import AlertSeverity


class DeadlineStatus(StrEnum):
    UNCONFIRMED = "unconfirmed"
    ON_TRACK = "on_track"
    AT_RISK = "at_risk"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class DeadlineThresholds:
    medium_days: int = 30
    high_days: int = 7

    def __post_init__(self) -> None:
        if not 0 < self.high_days < self.medium_days:
            raise ValueError("Invalid deadline thresholds")


def thresholds_for_project(project_id: UUID) -> DeadlineThresholds:
    """Override point for project-level policy; default until configurable."""
    _ = project_id
    return DeadlineThresholds()


def deadline_severity(
    due: date | None,
    as_of: date,
    status: DeadlineStatus,
    thresholds: DeadlineThresholds = DeadlineThresholds(),
) -> AlertSeverity | None:
    if due is None or status == DeadlineStatus.COMPLETED:
        return None
    days = (due - as_of).days
    if days <= 0:
        return AlertSeverity.CRITICAL
    if status == DeadlineStatus.ON_TRACK:
        return AlertSeverity.MEDIUM if days <= thresholds.high_days else AlertSeverity.LOW
    if days <= thresholds.high_days:
        return AlertSeverity.HIGH
    if days <= thresholds.medium_days:
        return AlertSeverity.MEDIUM
    return AlertSeverity.LOW


@dataclass(frozen=True, slots=True)
class ContractDeadline:
    id: UUID
    revision_id: UUID
    clause_id: UUID
    title: str
    quote: str
    page: int
    page_end: int
    due: date | None
    unresolved_reason: str | None


_MONTHS = {
    name: month
    for month, names in enumerate(
        (
            "january enero",
            "february febrero",
            "march marzo",
            "april abril",
            "may mayo",
            "june junio",
            "july julio",
            "august agosto",
            "september septiembre setiembre",
            "october octubre",
            "november noviembre",
            "december diciembre",
        ),
        1,
    )
    for name in names.split()
}
_MONTH = "|".join(_MONTHS)
_DATE = re.compile(
    rf"\b(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|"
    rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:de\s+)?(?P<month>{_MONTH})\s+(?:de\s+)?(?P<year>\d{{4}})|"
    rf"(?P<month_first>{_MONTH})\s+(?P<day_last>\d{{1,2}})(?:st|nd|rd|th)?[,]?\s+(?P<year_last>\d{{4}}))\b",
    re.IGNORECASE,
)
_RELATIVE = re.compile(
    r"\b\d+\s+(?:d[ií]as|semanas|meses|days|weeks|months)\s+"
    r"(?:desde|a partir de|a contar desde|tras|despu[eé]s de|from|after|following|of)\b",
    re.IGNORECASE,
)
_OBLIGATION = re.compile(
    r"\b(?:plazo|vencimiento|fecha l[ií]mite|a m[aá]s tardar|antes del?|"
    r"deber[aá]|entrega|hito|deadline|due|no later than|by|shall|milestone|delivery)\b",
    re.IGNORECASE,
)


# A declaration is itself an obligation. Require a date directly after the
# label's separator, not a mention in prose about a past or estimated date.
_COMPLETION_DECLARATION = re.compile(
    r"^\s*(?:(?:the\s+)?(?:contract(?:ual)?\s+)?"
    r"(?:completion date|date of (?:contract(?:ual)?\s+)?completion)"
    r"\s*(?::|=|(?:is|shall\s+be|will\s+be)\b)"
    r"|(?P<spanish>(?:la\s+)?fecha\s+(?:contractual\s+)?de\s+"
    r"finalizaci[oó]n(?:\s+contractual)?)"
    r"\s*(?::|=|(?:es|ser[aá]|se\s+fija\s+en)\b)\s*(?:el\s+)?)\s*",
    re.IGNORECASE,
)
_ES_NUMERIC_DATE = re.compile(r"(?<![\d/])(?P<dd>\d{2})/(?P<mm>\d{2})/(?P<yyyy>\d{4})(?![\d/])")


@dataclass(frozen=True, slots=True)
class DeadlineCandidate:
    due: date | None
    quote: str
    start: int
    end: int
    unresolved_reason: str | None


def extract_deadline_candidates(clause_text: str) -> tuple[DeadlineCandidate, ...]:
    """Conservative literal recognition, identical under AI mock and live execution.

    Each candidate is scoped to the sentence containing a deadline cue. Relative
    expressions remain unresolved even if another date appears in that sentence.
    Only an explicit Spanish completion-date label permits DD/MM/YYYY;
    other slash dates have no presumed locale or date order.
    """
    result = []
    for sentence in re.finditer(r"[^;\n.!?]+(?:[;.!?]|$)?", clause_text):
        raw = sentence.group()
        quote = raw.strip()
        declaration = _COMPLETION_DECLARATION.match(quote)
        obligation = _OBLIGATION.search(quote)
        relative = _RELATIVE.search(quote)
        if not (declaration or obligation or relative):
            continue
        start = sentence.start() + len(raw) - len(raw.lstrip())
        end = start + len(quote)
        if relative:
            result.append(DeadlineCandidate(None, quote, start, end, "relative_to_event"))
            continue
        matches = list(_DATE.finditer(quote))
        if declaration and declaration["spanish"]:
            numeric = list(_ES_NUMERIC_DATE.finditer(quote))
            if any(match.start() == declaration.end() for match in numeric):
                matches.extend(numeric)
        if (
            declaration
            and not obligation
            and not any(match.start() == declaration.end() for match in matches)
        ):
            continue
        if len(matches) > 1:
            result.append(DeadlineCandidate(None, quote, start, end, "ambiguous_multiple_dates"))
            continue
        if not matches:
            continue
        match = matches[0]
        try:
            if match.re is _ES_NUMERIC_DATE:
                due = date(int(match["yyyy"]), int(match["mm"]), int(match["dd"]))
            elif match["iso"]:
                due = date.fromisoformat(match["iso"])
            else:
                month = _MONTHS[(match["month"] or match["month_first"]).lower()]
                due = date(
                    int(match["year"] or match["year_last"]),
                    month,
                    int(match["day"] or match["day_last"]),
                )
        except ValueError:
            result.append(DeadlineCandidate(None, quote, start, end, "invalid_calendar_date"))
            continue
        result.append(DeadlineCandidate(due, quote, start, end, None))
    return tuple(result)


def deadline_identity(revision_id: UUID, clause_id: UUID, start: int) -> UUID:
    return uuid5(revision_id, f"contract_deadline/{clause_id}/{start}")
