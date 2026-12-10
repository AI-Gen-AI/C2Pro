"""Conservative, source-bound pre-award checks for the submitted XLSX triad.

No LLM, WBS inference, baseline approval, or new trust authority. Qualitative
matches and a completion date derived from a submitted commencement are
advisories, not confirmed breaches or scoring signals. Missing input is not a
clean result; an absence requires complete, single-revision schedule coverage.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.coherence.cross_document.findings import CrossDocProvisional
from src.coherence.models import Clause
from src.temporal.adapters.persistence.current_revision_sql import current_revision_lateral

SCOPE_RULE = "ADV-SCOPE-EXCLUSION-PROVISIONAL"
MILESTONE_RULE = "ADV-MILESTONE-MISSING-PROVISIONAL"
RELATIVE_RULE = "DET-CRS-SCHDEAD"

_MAX_ROWS = 10000
_SOURCE_ROWS_SQL = text(f"""
    SELECT u.document_id, u.revision_id, u.source_locator, u.family,
           u.blob_hash, u.payload,
           d.document_metadata->'source_units_by_revision'->(u.revision_id::text) AS coverage
      FROM document_source_units u
      JOIN documents d ON d.id=u.document_id AND d.tenant_id=u.tenant_id
           AND d.project_id=u.project_id AND d.document_type::text=u.family
      JOIN document_revisions r ON r.revision_id=u.revision_id
           AND r.document_id=u.document_id AND r.tenant_id=u.tenant_id
           AND r.project_id=u.project_id AND r.blob_hash=u.blob_hash
      CROSS JOIN LATERAL {current_revision_lateral("d.id", "d.tenant_id")} AS cur
     WHERE u.project_id=:project AND u.tenant_id=:tenant
       AND u.family=:family AND cur.canonical AND cur.revision_id=u.revision_id
       AND r.valid_to IS NULL
       AND NOT EXISTS (
           SELECT 1 FROM documents other
            WHERE other.project_id=d.project_id AND other.tenant_id=d.tenant_id
              AND other.document_type=d.document_type AND other.id<>d.id
       )
     ORDER BY u.document_id, u.source_locator
     LIMIT {_MAX_ROWS + 1}
""")


async def load_triad_sources(
    db: AsyncSession,
    project_id: UUID,
    tenant_id: UUID,
) -> dict[str, list[dict[str, Any]]]:
    """Only current revision rows with matching source hash, never model output."""
    result: dict[str, list[dict[str, Any]]] = {}
    for family in ("budget", "schedule"):
        rows = (
            (
                await db.execute(
                    _SOURCE_ROWS_SQL,
                    {
                        "project": project_id,
                        "tenant": tenant_id,
                        "family": family,
                    },
                )
            )
            .mappings()
            .all()
        )
        if len(rows) <= _MAX_ROWS:
            # Require a single submitted source per family; never silently mix revisions.
            identities = {(r["document_id"], r["revision_id"]) for r in rows}
            if len(identities) == 1:
                result[family] = [
                    {
                        **dict(r),
                        "document_id": str(r["document_id"]),
                        "revision_id": str(r["revision_id"]),
                    }
                    for r in rows
                ]
    return result


def _normalized(value: object) -> tuple[str, list[int]]:
    raw = str(value or "")
    chars: list[str] = []
    offsets: list[int] = []
    for pos, original in enumerate(raw):
        folded = (
            "".join(
                ch
                for ch in unicodedata.normalize("NFKD", original)
                if not unicodedata.combining(ch)
            )
            .casefold()
            .replace("&", " and ")
        )
        for ch in folded:
            if ch.isspace():
                if not chars or chars[-1] == " ":
                    continue
                ch = " "
            chars.append(ch)
            offsets.append(pos)
    if chars and chars[-1] == " ":
        chars.pop()
        offsets.pop()
    return "".join(chars), offsets


def _plain(value: object) -> str:
    return _normalized(value)[0]


def _quote(clause: Clause, start: int, end: int) -> str:
    _, offsets = _normalized(clause.text)
    return (
        clause.text[offsets[start] : offsets[end - 1] + 1]
        if 0 <= start < end <= len(offsets)
        else ""
    )


def _tokens(value: object) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+", _plain(value)))


def _contract_clauses(clauses: Sequence[Clause]) -> list[Clause]:
    contract = [
        c
        for c in clauses
        if c.data.get("source") in {"persisted_clause", "contract_ingestion_deterministic"}
        and c.data.get("source_document_type") == "contract"
        and c.data.get("document_id")
        and isinstance(c.data.get("evidence_location"), dict)
        and c.data["evidence_location"].get("revision_id")
    ]
    identities = {
        (c.data["document_id"], c.data["evidence_location"]["revision_id"]) for c in contract
    }
    # Do not combine a duration or exclusion from one contract with a start
    # or obligation from another contract/revision.
    return contract if len(identities) == 1 else []


def _source(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "family": row["family"],
        "document_id": row["document_id"],
        "revision_id": row["revision_id"],
        "source_locator": row["source_locator"],
        "blob_sha256": row["blob_hash"],
    }


def _row_payload(row: Mapping[str, Any]) -> Mapping[str, Any]:
    value = row.get("payload")
    return value if isinstance(value, Mapping) else {}


def _complete(rows: Sequence[Mapping[str, Any]]) -> bool:
    if not rows:
        return False
    coverage = rows[0].get("coverage")
    return (
        isinstance(coverage, Mapping)
        and coverage.get("state") == "SOURCE_OBSERVED"
        and coverage.get("parser_coverage") == "COMPLETE"
        and coverage.get("units") == len(rows)
        and all(r.get("coverage") == coverage for r in rows)
    )


def triad_sources_complete(
    clauses: Sequence[Clause], sources: Mapping[str, list[dict[str, Any]]]
) -> bool:
    """Conservative lifecycle guard: missing/partial sources cannot resolve old warnings."""
    return bool(_contract_clauses(clauses)) and all(
        _complete(sources.get(family, [])) for family in ("budget", "schedule")
    )


def _date(value: object) -> date | None:
    # Rows may contain native Excel midnight datetimes serialized by source_units.
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} 00:00:00", value):
        value = value[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


# Match a numeric duration only in a completion obligation, explicitly tied to
# commencement. Never equate notice periods, payment periods, or work days
# with the Time for Completion.
_DURATION = re.compile(
    r"\b(?:within|no later than|en un plazo de|dentro de|plazo de)\s+"
    r"(?:[a-z -]{1,60}\(\s*)?(\d{1,5})\s*\)?\s+"
    r"(?:calendar\s+days?|days?|dias(?:\s+naturales)?)\s+"
    r"(?:from|after|desde|a partir de)\s+(?:the\s+|la\s+|el\s+)?"
    r"(?:commencement date|notice to proceed|fecha de inicio|orden de inicio)\b"
)
_COMPLETION = re.compile(
    r"\b(?:complete (?:the |all |whole |whole of the )*(?:works|work)|"
    r"time for completion|taking[- ]over certificate|finalizaci[oó]n de las obras|"
    r"terminaci[oó]n de las obras|(?:finalizar|terminar|completar) (?:las )?obras)\b"
)
_COMMENCEMENT = re.compile(
    r"^(?:commencement date|notice to proceed|fecha de inicio|orden de inicio)"
    r"(?:\s*\((?:notice to proceed|ntp|orden de inicio)\))?$"
)
_FIXED_START = re.compile(
    r"\b(?:commencement date|notice to proceed|fecha de inicio|orden de inicio)\s+"
    r"(?:is|shall be|will be|es|sera|se fija en)\s+(\d{4}-\d{2}-\d{2})\b"
)


def _relative_advisory(
    clauses: Sequence[Clause],
    rows: Sequence[Mapping[str, Any]],
    finish: Mapping[str, Any] | None,
) -> CrossDocProvisional | None:
    if (
        not finish
        or not _complete(rows)
        or finish.get("reason")
        or finish.get("unassessed_rows", 0)
    ):
        return None
    # Prefer the existing explicit-date comparator when a completion date exists
    # (including ambiguous dates, which it deliberately does not resolve).
    if any(isinstance(c.data.get("completion_deadline"), Mapping) for c in clauses):
        return None
    durations: list[tuple[int, Clause, str]] = []
    explicit_starts: dict[date, Clause] = {}
    for c in clauses:
        raw = _plain(c.text)
        for match in _FIXED_START.finditer(raw):
            start = _date(match.group(1))
            if start:
                explicit_starts[start] = c
        for match in _DURATION.finditer(raw):
            # Scope the obligation to the sentence containing the duration.
            left = max(raw.rfind(".", 0, match.start()), raw.rfind(";", 0, match.start()))
            prefix = raw[left + 1 : match.start()]
            if _COMPLETION.search(prefix) and 0 < int(match.group(1)) <= 36500:
                durations.append((int(match.group(1)), c, _quote(c, match.start(), match.end())))
    if not durations or len({d for d, _, _ in durations}) != 1 or len(explicit_starts) > 1:
        return None
    days, clause, quote = durations[0]
    starts = [
        (r, _date(_row_payload(r).get("start_date")))
        for r in rows
        if _COMMENCEMENT.fullmatch(_plain(_row_payload(r).get("task")))
        and _date(_row_payload(r).get("start_date")) is not None
        and _date(_row_payload(r).get("start_date")) == _date(_row_payload(r).get("end_date"))
    ]
    conditional = not explicit_starts
    if conditional and len(starts) != 1:
        return None
    if explicit_starts:
        start_date: date = next(iter(explicit_starts))
        # A conflicting observed commencement cannot silently replace the contract date.
        if starts and any(value != start_date for _, value in starts):
            return None
    else:
        start_date = starts[0][1]  # type: ignore[assignment]
        # Guard: starts list was filtered for _date(...) is not None above;
        # if None appears at runtime, return early.
        if start_date is None:
            return None
    if start_date is None:
        return None
    end = _date(finish.get("date"))
    end_row = next(
        (
            r
            for r in rows
            if r["source_locator"] == finish.get("source_locator")
            and r["revision_id"] == finish.get("revision_id")
            and r["document_id"] == finish.get("document_id")
        ),
        None,
    )
    if end is None or end_row is None or end != _date(_row_payload(end_row).get("end_date")):
        return None
    try:
        deadline = start_date + timedelta(days=days)
    except OverflowError:
        return None
    delta = (end - deadline).days
    if delta <= 0:
        return None
    pointers = [_source(end_row)]
    clause_ids = clause.id
    if conditional:
        pointers.append(_source(starts[0][0]))
    else:
        start_clause = explicit_starts[start_date]
        if start_clause.id != clause.id:
            clause_ids += f"|{start_clause.id}"
    return CrossDocProvisional(
        rule_id=RELATIVE_RULE,
        category="TIME",
        left_key="schedule_end",
        left_value=float(end.toordinal()),
        right_key="contract_deadline",
        right_value=float(deadline.toordinal()),
        delta=float(delta),
        summary="Submitted schedule exceeds the relative contractual completion duration",
        source_clause_id=clause_ids,
        evidence={
            "expected": {
                "date": deadline.isoformat(),
                "document_id": clause.data["document_id"],
                "revision_id": clause.data["evidence_location"]["revision_id"],
            },
            "observed": dict(finish),
            "relative_duration": {
                "days": days,
                "start": start_date.isoformat(),
                "start_basis": "SUBMITTED_COMMENCEMENT"
                if conditional
                else "EXPLICIT_CONTRACT_DATE",
            },
            "sources": pointers,
            "source_quote": quote,
        },
    )


_EXCLUSION = re.compile(
    r"\b(?:excluded from (?:the )?(?:works|scope)(?: of work)?|"
    r"excluidos? del alcance|fuera del alcance)\s*:\s*([^.!?]+)"
)
_STOP = frozenset(
    {
        "the",
        "of",
        "a",
        "an",
        "and",
        "for",
        "to",
        "de",
        "del",
        "la",
        "el",
        "los",
        "las",
        "y",
        "en",
        "para",
        "un",
        "una",
    }
)


def _exclusion_phrases(clause: Clause) -> list[tuple[tuple[str, ...], str]]:
    phrases = []
    for match in _EXCLUSION.finditer(_plain(clause.text)):
        # Only the explicit exclusion list, preserving its qualifications.
        for part in re.finditer(r"[^;]+", match.group(1)):
            fragment = re.sub(r"^\s*(?:and|y)?\s*\([a-z]\)\s*", "", part.group())
            words = [w for w in _tokens(fragment) if w not in _STOP]
            if len(words) >= 2:
                quote = _quote(clause, match.start(), match.end())
                phrases.append((tuple(words[:2]), quote))
    return phrases


def _contains(words: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    return any(words[i : i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def _scope_advisories(
    clauses: Sequence[Clause],
    rows: Sequence[Mapping[str, Any]],
) -> list[CrossDocProvisional]:
    output = []
    exclusions = [
        (clause, phrase, quote)
        for clause in clauses
        for phrase, quote in _exclusion_phrases(clause)
    ]
    for row in rows:
        payload = _row_payload(row)
        if payload.get("kind") != "line_item":
            continue
        name = str(payload.get("item") or "").strip()
        words = tuple(w for w in _tokens(name) if w not in _STOP)
        if not words:
            continue
        for clause, phrase, quote in exclusions:
            if not _contains(words, phrase):
                continue
            output.append(
                CrossDocProvisional(
                    rule_id=SCOPE_RULE,
                    category="SCOPE",
                    left_key="excluded_item",
                    left_value=1,
                    right_key="allowed_item",
                    right_value=0,
                    delta=1,
                    summary=f"Possible out-of-scope budget line: {name}. Matches an explicit contractual exclusion; verify its qualifications before award.",
                    source_clause_id=clause.id,
                    evidence={"sources": [_source(row)], "source_quote": quote},
                    reason="EXCLUSION_MATCH_REQUIRES_SCOPE_CONFIRMATION",
                )
            )
            break
    return output


# Require a named, explicitly identified contractual milestone in a mandatory
# sentence. A general reference to the milestone table is not an obligation
# for a new ID; neither is an unexplained payment code.
_MILESTONE = re.compile(
    r"\b(?:hito|milestone)\s+([a-z]+[- ]?\d+)\s*(?:[.:\-]|\b)\s*"
    r"([^.!?;]{5,300})"
)
_MANDATORY = re.compile(
    r"\b(?:shall|must|debera|deberan|se exige)\s+(?:"
    r"achieve|obtain|complete|deliver|submit|provide|perform|commission|"
    r"alcanzar|obtener|completar|entregar|presentar|realizar|ejecutar|finalizar)\b"
)
_VERBS = frozenset(
    {
        "shall",
        "must",
        "contractor",
        "debera",
        "contratista",
        "obtener",
        "achieve",
        "obtain",
        "complete",
        "completar",
        "entregar",
        "deliver",
        "por",
        "antes",
        "fecha",
        "may",
        "mayo",
        "on",
        "by",
        "el",
        "dia",
        "hito",
        "milestone",
    }
)


def _milestone_advisories(
    clauses: Sequence[Clause],
    rows: Sequence[Mapping[str, Any]],
) -> list[CrossDocProvisional]:
    # Absence is only a comparison against the complete observed worksheet.
    # An activity without a name means the inventory cannot establish absence.
    if not _complete(rows) or any(not _row_payload(r).get("task") for r in rows):
        return []
    activity_ids = set()
    activity_names = []
    for row in rows:
        payload = _row_payload(row)
        activity_names.append(_tokens(payload.get("task")))
        for key in ("source_activity_id", "source_milestone_id"):
            if payload.get(key):
                activity_ids.add("".join(_tokens(payload[key])))
    output = []
    seen = set()
    for clause in clauses:
        for match in _MILESTONE.finditer(_plain(clause.text)):
            ident, obligation = match.groups()
            if not _MANDATORY.search(obligation):
                continue
            key = "".join(_tokens(ident))
            if (
                key in seen
                or key in activity_ids
                or any(
                    any(
                        "".join(name[i : i + length]) == key
                        for i in range(len(name))
                        for length in (1, 2)
                    )
                    for name in activity_names
                )
            ):
                continue
            terms = tuple(
                w
                for w in _tokens(obligation)
                if w not in _STOP and w not in _VERBS and not w.isdigit() and w != key
            )
            # If a distinctive obligation label is present in any row, do not
            # report absence merely because the activity uses a different ID.
            if len(terms) < 2 or any(set(terms[:2]).issubset(set(name)) for name in activity_names):
                continue
            seen.add(key)
            output.append(
                CrossDocProvisional(
                    rule_id=MILESTONE_RULE,
                    category="TIME",
                    left_key="required_milestone",
                    left_value=1,
                    right_key="observed_milestone",
                    right_value=0,
                    delta=1,
                    summary=(
                        f"Required milestone {ident.upper()} not located in the submitted schedule "
                        f"({len(rows)} activities in the complete observed worksheet; document "
                        f"{rows[0]['document_id']}, revision {rows[0]['revision_id']}). "
                        "Confirm mapping or add the milestone before award. "
                        "The linked row opens the searched worksheet, not the missing activity."
                    ),
                    source_clause_id=clause.id,
                    # No invented row for an absent activity. Reference the real
                    # schedule revision and explicitly describe the searched scope.
                    evidence={
                        "source_quote": _quote(clause, match.start(), match.end()),
                        "sources": [_source(rows[0])],
                    },
                    reason="MILESTONE_NOT_LOCATED_IN_OBSERVED_SCHEDULE",
                )
            )
    return output


def assess_triad_advisories(
    clauses: Sequence[Clause],
    sources: Mapping[str, list[dict[str, Any]]],
    schedule_finish: Mapping[str, Any] | None,
) -> list[CrossDocProvisional]:
    contract = _contract_clauses(clauses)
    if not contract:
        return []
    budget = sources.get("budget", [])
    schedule = sources.get("schedule", [])
    result = _scope_advisories(contract, budget) + _milestone_advisories(contract, schedule)
    relative = _relative_advisory(contract, schedule, schedule_finish)
    if relative is not None:
        result.append(relative)
    return result
