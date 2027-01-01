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
# A direct affirmative declaration is also binding, even without a modal.
_DEADLINE_LABEL = re.compile(
    r"^\s*(?:(?:the|el|la)\s+)?(?:deadline|plazo|fecha l[ií]mite|vencimiento)"
    r"(?:\s+(?:for|of|para|de)\s+[^,:;]+?)?\s*"
    r"(?:[:=]|\b(?:is|shall be|will be|es|ser[aá](?: de)?|se fija en)\b)\s*(?:el\s+)?$",
    re.IGNORECASE,
)
_EN_LIMIT = r"(?:by|no\s+later\s+than|on\s+or\s+before|before)"
_ES_LIMIT = r"(?:antes\s+de[l]?|a\s+m[aá]s\s+tardar|como\s+m[aá]ximo|el)"
_DELIVERY_DUE = re.compile(
    rf"^\s*(?:the\s+)?delivery\s+(?:is\s+)?due(?:\s+(?:on|{_EN_LIMIT}))?\s+$"
    rf"|^\s*(?:la\s+)?entrega\s+{_ES_LIMIT}\s+(?:el\s+)?$",
    re.IGNORECASE,
)
# Bind the time connector to the performance verb, not a date near a mention of delivery.
_EN_PERFORMANCE = re.compile(
    r"\b(?:shall|must|will)\s+(?:be\s+(?:completed|finished|delivered)|"
    r"(?:achieve|reach|attain|complete|finish|deliver)(?:\s+[\w'-]+){0,10}?)\s+"
    rf"(?:{_EN_LIMIT}|within)\s+$",
    re.IGNORECASE,
)
_ES_PERFORMANCE = re.compile(
    r"\b(?:(?:deber[aá]n?\s+(?:completar(?:se)?|finalizar(?:se)?|terminar(?:se)?|"
    r"entregar(?:se)?|realizar(?:se)?))|(?:se\s+)?(?:entregar[aá]n?|finalizar[aá]n?|terminar[aá]n?))"
    r"(?:\s+[\w'-]+){0,10}?\s+"
    rf"(?:{_ES_LIMIT}|dentro\s+de)\s+(?:el\s+)?$",
    re.IGNORECASE,
)
_WORKS_OR_DELIVERY = re.compile(
    r"\b(?:works?|project|proyecto|completion|milestones?|hitos?|obras?|delivery|deliver(?:ed)?|"
    r"entrega(?:r(?:se|[aá]n?)?)?)\b",
    re.IGNORECASE,
)
_NOT_BINDING = re.compile(
    r"\b(?:not|never|without|sin|nunca)\b|n['’]t\b|"
    r"\bno\b(?!\s+(?:later\s+than|m[aá]s\s+tarde\s+de)\b)",
    re.IGNORECASE,
)
_PAST_PERFORMANCE = re.compile(
    r"\b(?:was|were|has|have|had)\s+(?:already\s+)?(?:been\s+)?"
    r"(?:completed|delivered|finished|made)\b|"
    r"\b(?:se\s+(?:complet[oó]|entreg[oó]|finaliz[oó]|termin[oó])|"
    r"(?:fue|fueron|ha|han|hab[ií]a|hab[ií]an)\s+(?:sido\s+)?"
    r"(?:completad|entregad|finalizad|realizad|terminad)[oa]s?)\b",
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
    numeric = list(_ES_NUMERIC_DATE.finditer(quote))
    spanish_declaration = bool(declaration and declaration["spanish"])
    for match in numeric:
        if spanish_declaration and declaration and match.start() == declaration.end():
            matches.extend(numeric)
            break
        if _ES_PERFORMANCE.search(quote[: match.start()]):
            matches.extend(numeric)
            break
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


def _has_binding_prefix(prefix: str) -> bool:
    if _DEADLINE_LABEL.fullmatch(prefix) or _DELIVERY_DUE.match(prefix):
        return True
    return bool(
        _WORKS_OR_DELIVERY.search(prefix)
        and (_EN_PERFORMANCE.search(prefix) or _ES_PERFORMANCE.search(prefix))
    )


def _has_direct_date(
    body: str, declaration: re.Match[str] | None, matches: list[re.Match[str]]
) -> bool:
    if declaration:
        return any(match.start() == declaration.end() for match in matches)
    return any(_has_binding_prefix(body[: match.start()]) for match in matches)


def _has_binding_relative(body: str, declaration: re.Match[str] | None) -> bool:
    if not (relative := _RELATIVE.search(body)):
        return False
    if declaration:
        return relative.start() == declaration.end()
    return _has_binding_prefix(body[: relative.start()])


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
    if _NOT_BINDING.search(body) or _PAST_PERFORMANCE.search(body):
        return None
    practical_cues = list(_PRACTICAL_COMPLETION_CUE.finditer(body))
    start = offset + len(raw) - len(stripped)
    end = start + len(quote)
    if practical_cues:
        matches = _practical_completion_matches(body, practical_cues)
    else:
        matches = _dates_for_sentence(body, declaration)
    if not practical_cues and _has_binding_relative(body, declaration):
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
