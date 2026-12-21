"""Contractual time obligations. No implicit clock or inferred relative dates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID, uuid5

from src.alerts.domain.enums import AlertSeverity

CONTRACT_DEADLINE_RULE_ID = "contract_deadline"


class DeadlineStatusRequired(ValueError):
    def __init__(self) -> None:
        super().__init__(
            "Para cerrar esta alerta de plazo, márcala como Cumplido y añade un comentario."
        )


def require_generic_alert(rule_id: str | None) -> None:
    if rule_id == CONTRACT_DEADLINE_RULE_ID:
        raise DeadlineStatusRequired()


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
    thresholds: DeadlineThresholds = DeadlineThresholds(),
) -> AlertSeverity | None:
    if due is None:
        return None
    days = (due - as_of).days
    if days <= 0:
        return AlertSeverity.CRITICAL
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
# "Shall", "by", and "due" alone do not identify a time obligation for the works.
_DEADLINE_LABEL = re.compile(
    r"^\s*(?:(?:the|el|la)\s+)?(?:deadline|plazo|fecha l[ií]mite|vencimiento)"
    r"\s*(?=[:=]|\b(?:for|of|para|de|is|shall|will|es|ser[aá]|se)\b)",
    re.IGNORECASE,
)
_DELIVERY_CONTEXT = re.compile(
    r"\b(?:deliver(?:y)?|entreg(?:a|ar|ar[aá])|milestone|hito|"
    r"(?:complete|finish)\s+(?:the\s+)?(?:works?|project)|achieve\s+completion|"
    r"completion\s+of\s+(?:the\s+)?works|works?\s+shall\s+be\s+completed|"
    r"obras?\s+(?:deber[aá]n?\s+)?(?:finaliz(?:ar|ar[aá]n?)|termin(?:ar|ar[aá]n?))|"
    r"(?:finaliz(?:ar|ar[aá]|aci[oó]n)|termin(?:ar|ar[aá]|aci[oó]n)|fin)"
    r"\s+(?:de\s+)?(?:la[s]?\s+)?obras?)\b",
    re.IGNORECASE,
)
_OTHER_SUBJECT = re.compile(
    r"\b(?:warrant(?:y|ies)|guarantees?|guarantee[d]?\s+period|garant[ií]as?|"
    r"bids?|tenders?|offers?|proposals?|ofertas?|licitaci[oó]n|propuestas?|"
    r"liquidated\s+damages|penalt(?:y|ies)|penalizaci[oó]n|penalizaciones|multas?)\b",
    re.IGNORECASE,
)
_NON_BINDING_CONTEXT = re.compile(
    r"\b(?:estimated|tentative|indicative|actual|forecast(?:ed)?|anticipated|"
    r"estimad[ao]|tentativ[ao]|orientativ[ao]|previst[ao]|provisional)\b",
    re.IGNORECASE,
)
_DIRECT_DATE_CUE = re.compile(
    r"(?:[:=]|\b(?:is|shall\s+be|will\s+be|es|ser[aá]|se\s+fija\s+en|"
    r"due(?:\s+on)?|by|no\s+later\s+than|on\s+or\s+before|a\s+m[aá]s\s+tardar|"
    r"antes\s+de[l]?|como\s+m[aá]ximo|entreg(?:ar|ar[aá]n?)|finaliz(?:ar|ar[aá]n?)|"
    r"termin(?:ar|ar[aá]n?))\b)\s*(?:el\s+)?$",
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
_PRACTICAL_COMPLETION_CUE = re.compile(
    r"\b(?:shall|must)\s+(?:achieve|reach|attain)\s+practical\s+completion\s+"
    r"(?:no\s+later\s+than|by|on\s+or\s+before)\s+",
    re.IGNORECASE,
)
_DATE_ALTERNATIVE = re.compile(
    r"\s*(?:[,(/]\s*)?(?:or|and|to|until)\s+(?:(?:on|by|no\s+later\s+than)\s+)?",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DeadlineCandidate:
    due: date | None
    quote: str
    start: int
    end: int
    unresolved_reason: str | None


# A dot between digits belongs to a section number (or decimal), not a sentence break.
_SENTENCE = re.compile(r"(?:[^;\n.!?]|(?<=\d)\.(?=\d))+[;.!?]?")
_NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+)+[ \t]+")


def _dates_for_sentence(quote: str, declaration: re.Match[str] | None) -> list[re.Match[str]]:
    matches = list(_DATE.finditer(quote))
    if declaration and declaration["spanish"]:
        numeric = list(_ES_NUMERIC_DATE.finditer(quote))
        if any(match.start() == declaration.end() for match in numeric):
            matches.extend(numeric)
    return matches


def _parse_date(match: re.Match[str]) -> date:
    if match.re is _ES_NUMERIC_DATE:
        return date(int(match["yyyy"]), int(match["mm"]), int(match["dd"]))
    if match["iso"]:
        return date.fromisoformat(match["iso"])
    return date(
        int(match["year"] or match["year_last"]),
        _MONTHS[(match["month"] or match["month_first"]).lower()],
        int(match["day"] or match["day_last"]),
    )


def _has_deadline_subject(quote: str) -> bool:
    return bool(_DEADLINE_LABEL.match(quote) or _DELIVERY_CONTEXT.search(quote))


def _has_direct_date(
    quote: str, declaration: re.Match[str] | None, matches: list[re.Match[str]]
) -> bool:
    if declaration:
        return any(match.start() == declaration.end() for match in matches)
    return any(_DIRECT_DATE_CUE.search(quote[: match.start()]) for match in matches)


def _practical_completion_matches(body: str, cues: list[re.Match[str]]) -> list[re.Match[str]]:
    matches: list[re.Match[str]] = []
    for cue in cues:
        if match := _practical_completion_date(body, cue.end()):
            matches.append(match)
            alternative = _DATE_ALTERNATIVE.match(body, match.end())
            if alternative and (
                other := _DATE.match(body, alternative.end())
                or _ES_NUMERIC_DATE.match(body, alternative.end())
            ):
                matches.append(other)
    return matches


def _practical_completion_date(body: str, pos: int) -> re.Match[str] | None:
    if match := _DATE.match(body, pos):
        return match
    numeric = _ES_NUMERIC_DATE.match(body, pos)
    # No locale guess in English. A first component larger than 12 rules out MM/DD.
    return numeric if numeric and int(numeric["dd"]) > 12 else None


def _deadline_in_sentence(raw: str, offset: int) -> DeadlineCandidate | None:
    stripped = raw.lstrip()
    quote = stripped.rstrip()
    heading = _NUMBERED_HEADING.match(quote)
    body = quote[heading.end() :] if heading else quote
    declaration = _COMPLETION_DECLARATION.match(body)
    if _OTHER_SUBJECT.search(body) or _NON_BINDING_CONTEXT.search(body):
        return None
    practical_cues = list(_PRACTICAL_COMPLETION_CUE.finditer(body))
    if not (declaration or practical_cues or _has_deadline_subject(body)):
        return None
    start = offset + len(raw) - len(stripped)
    end = start + len(quote)
    if practical_cues:
        matches = _practical_completion_matches(body, practical_cues)
    else:
        matches = _dates_for_sentence(body, declaration)
    if not practical_cues and _RELATIVE.search(body):
        if matches and not _has_direct_date(body, declaration, matches):
            return None
        return DeadlineCandidate(None, quote, start, end, "relative_to_event")
    if not matches or (not practical_cues and not _has_direct_date(body, declaration, matches)):
        return None
    if len(matches) > 1 or len(practical_cues) > 1:
        return DeadlineCandidate(None, quote, start, end, "ambiguous_multiple_dates")
    try:
        due = _parse_date(matches[0])
    except ValueError:
        return DeadlineCandidate(None, quote, start, end, "invalid_calendar_date")
    return DeadlineCandidate(due, quote, start, end, None)


def extract_deadline_candidates(clause_text: str) -> tuple[DeadlineCandidate, ...]:
    """Recognize dates literally; never infer calendar dates for relative obligations."""
    return tuple(
        candidate
        for sentence in _SENTENCE.finditer(clause_text)
        if (candidate := _deadline_in_sentence(sentence.group(), sentence.start())) is not None
    )


def deadline_identity(revision_id: UUID, clause_id: UUID, start: int, *, quote: str = "") -> UUID:
    if heading := _NUMBERED_HEADING.match(quote):
        # The previous splitter began the candidate after the last heading dot.
        # Preserve that key for already-saved numbered obligations on reprocessing.
        start += heading[0].rfind(".") + 1
    return uuid5(revision_id, f"contract_deadline/{clause_id}/{start}")
