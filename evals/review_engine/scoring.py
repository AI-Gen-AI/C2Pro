"""WP7 deterministic evaluation types. Private values must not be logged."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from enum import Enum


class Presence(str, Enum):
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, repr=False)
class Anchor:
    text: str
    clause: str = ""
    page: int | None = None


@dataclass(frozen=True, repr=False)
class Control:
    key: str
    present: bool
    critical: bool
    anchor: str = ""
    clause: str = ""
    page: int | None = None
    figures: str = ""
    dimension: str = ""
    related: tuple[Anchor, ...] = ()


@dataclass(frozen=True, repr=False)
class Citation:
    text: str
    verified: bool
    clause: str = ""
    page: int | None = None


@dataclass(frozen=True, repr=False)
class Finding:
    key: str
    control: str | None
    presence: Presence
    critical: bool
    citations: tuple[Citation, ...] = ()
    false: bool = False
    confirmed_controls: frozenset[str] = frozenset()
    figures_match: bool | None = None
    title: str = ""
    description: str = ""


def _token_list(text: str) -> list[str]:
    value = unicodedata.normalize("NFKC", text).casefold().replace("\u00ad", "")
    value = re.sub(r"(?<=\w)[-\u2010\u2011]\s*\n\s*(?=\w)", "", value)
    return re.findall(r"[^\W_]+", value)


def tokens(text: str) -> Counter[str]:
    return Counter(_token_list(text))


SHORT_ANCHOR_WORDS = 8


def _longest_common_run(a: list[str], b: list[str]) -> int:
    best = 0
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0] * (len(b) + 1)
        for j, y in enumerate(b, start=1):
            if x == y:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def overlap(anchor: str, quote: str) -> bool:
    """Ordered match: a short anchor (< 8 words) must appear whole and contiguous;
    a longer one must share a contiguous run of at least half its words.

    A bag-of-words rule let 2-3 word anchors of common words match almost any
    quote (Gate0-R1: 18 "ambiguous" findings), so order now matters.
    """
    expected = _token_list(anchor)
    if not expected:
        return False
    got = _token_list(quote)
    if len(expected) < SHORT_ANCHOR_WORDS:
        n = len(expected)
        return any(got[i : i + n] == expected for i in range(len(got) - n + 1))
    return 2 * _longest_common_run(expected, got) >= len(expected)


def location(control: Control, finding: Finding) -> str:
    verified = [c for c in finding.citations if c.verified]
    anchors = (Anchor(control.anchor, control.clause, control.page), *control.related)
    if any(overlap(a.text, c.text) for a in anchors for c in verified):
        return "verified"
    candidate = any(
        a.clause.strip()
        and a.page is not None
        and c.clause.strip().casefold() == a.clause.strip().casefold()
        and c.page is not None
        and abs(c.page - a.page) <= 1
        for a in anchors
        for c in finding.citations
    )
    if candidate:
        return "verified" if control.key in finding.confirmed_controls else "candidate"
    return "none"


def coverage_presence(status: str) -> Presence:
    """WP3 control-coverage states, never infer from findings."""
    if status in ("CONFORME", "CON_RIESGO"):
        return Presence.PRESENT
    if status == "AUSENTE":
        return Presence.ABSENT
    if status in ("NO_APLICA", "EN_DOCUMENTO_NO_APORTADO"):
        return Presence.UNKNOWN
    raise ValueError("unknown control coverage state")


def score_controls(
    controls: tuple[Control, ...],
    findings: tuple[Finding, ...],
    coverage: tuple[tuple[str, str], ...],
) -> dict[str, int]:
    truth = {c.key: c for c in controls}
    if not truth or len(truth) != len(controls):
        raise ValueError("oracle must have unique controls")
    if len({f.key for f in findings}) != len(findings):
        raise ValueError("duplicate finding identity")
    result = {
        "controls": len(controls),
        "present_total": sum(c.present for c in controls),
        "critical_total": sum(c.critical for c in controls),
        "presence_correct": 0,
        "presence_unknown": 0,
        "presence_conflicting": 0,
        "located": 0,
        "location_candidates": 0,
        "critical_covered": 0,
        "false_critical_controls": 0,
        "false_critical_absences": 0,
        "invented_critical_findings": 0,
        "unmatched_critical_findings": 0,
        "citations_total": 0,
        "citations_verified": 0,
        "figures_expected": sum(bool(c.figures.strip()) for c in controls),
        "figures_correct": 0,
        "figures_wrong": 0,
        "figures_pending": 0,
    }
    for f in findings:
        result["citations_total"] += len(f.citations)
        result["citations_verified"] += sum(c.verified for c in f.citations)
        if f.critical and (
            f.false or not f.citations or any(not c.verified for c in f.citations)
        ):
            result["invented_critical_findings"] += 1
        if f.critical and f.control not in truth:
            result["unmatched_critical_findings"] += 1
    states: dict[str, set[Presence]] = {}
    for key, status in coverage:
        if key not in truth:
            raise ValueError("coverage control not in oracle")
        states.setdefault(key, set()).add(coverage_presence(status))
    for c in controls:
        assigned = [f for f in findings if f.control == c.key]
        valid = [f for f in assigned if not f.false]
        observed = states.get(c.key, set())
        if not observed or observed == {Presence.UNKNOWN}:
            result["presence_unknown"] += 1
        elif len(observed) > 1:
            result["presence_conflicting"] += 1
        elif observed == {Presence.PRESENT if c.present else Presence.ABSENT}:
            result["presence_correct"] += 1
        critical = [f for f in assigned if f.critical]
        if critical and not c.critical:
            result["false_critical_controls"] += 1
        if c.present and any(f.presence == Presence.ABSENT for f in critical):
            result["false_critical_absences"] += 1
        expected_presence = Presence.PRESENT if c.present else Presence.ABSENT
        if c.critical and any(
            f.critical and f.presence == expected_presence for f in valid
        ):
            result["critical_covered"] += 1
        if c.present:
            locations = {
                location(c, f) for f in valid if f.presence == Presence.PRESENT
            }
            if "verified" in locations:
                result["located"] += 1
            elif "candidate" in locations:
                result["location_candidates"] += 1
        if c.figures.strip():
            values = {f.figures_match for f in valid if f.figures_match is not None}
            if values == {True}:
                result["figures_correct"] += 1
            elif False in values:
                result["figures_wrong"] += 1
            else:
                result["figures_pending"] += 1
    return result


def score_problems(
    problems: tuple[Control, ...], findings: tuple[Finding, ...]
) -> dict[str, int]:
    """Gate 0: evidence matches problems, not EPC control identifiers."""
    keys = {p.key for p in problems}
    if not keys or len(keys) != len(problems):
        raise ValueError("invalid problem oracle")
    if len({f.key for f in findings}) != len(findings):
        raise ValueError("duplicate finding identity")
    found: set[str] = set()
    candidates: set[str] = set()
    ambiguous = 0
    for f in findings:
        if f.false:
            continue
        matches = [(p.key, location(p, f)) for p in problems]
        exact = {key for key, status in matches if status == "verified"}
        possible = {key for key, status in matches if status == "candidate"}
        # Problem-centric: a finding may legitimately cover several problems.
        found |= exact
        candidates |= possible
        if len(exact) > 1 or (not exact and len(possible) > 1):
            ambiguous += 1  # diagnostic only, no longer suppresses detection
    return {
        "problems_total": len(problems),
        "problems_detected": len(found),
        "problem_candidates": len(candidates - found),
        "ambiguous_findings": ambiguous,
        "citations_total": sum(len(f.citations) for f in findings),
        "citations_verified": sum(c.verified for f in findings for c in f.citations),
        "invented_critical_findings": sum(
            f.critical
            and (f.false or not f.citations or any(not c.verified for c in f.citations))
            for f in findings
        ),
    }
