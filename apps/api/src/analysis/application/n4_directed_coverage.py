"""Deterministic whole-document coverage, scoped recovery and safe aggregation.

Model coverage is an attestation, not proof of semantic recall. All page
numbers refer to the original physical PDF, not the position in a retry.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS
from src.core.ai.review.prompts.review_global_v1 import PAGE_MARKER, ReviewGlobalOutput
from src.core.ai.review.spend import N4Findings

NOT_EXAMINED = "NOT_EXAMINED"
MODEL_GAP = "MODEL_DID_NOT_EXAMINE_WINDOW"
CONTROL_GAP = "CONTROL_COVERAGE_INCOMPLETE_OR_DUPLICATED"
RECOVERY_REASONS = frozenset({MODEL_GAP, CONTROL_GAP})
# Known billed failures can stop recovery; unknown/escrow never authorize
# graph completion or a new call.
CLOSED_RECOVERY_STOPS = frozenset({
    *RECOVERY_REASONS, "REVIEW_OUTPUT_TRUNCATED", "INVALID_PROVIDER_ENVELOPE",
})
_HEADING = re.compile(
    r"^(?:[0-9]{1,3}(?:\.[0-9]{1,3})*[.)]?\s+|"
    r"(?:annex|anexo|schedule|article|art[ií]culo|section|secci[oó]n|cl[aá]usula)\s+)",
    re.IGNORECASE,
)


RISK_FINDING_TYPES = frozenset({"RIESGO", "INCOHERENCIA"})


def enforce_risk_states(
    rows: Iterable[Sequence[str]], findings: Iterable[dict[str, Any]],
) -> list[tuple[str, str]]:
    """A control with any accepted RIESGO/INCOHERENCIA finding is never CONFORME.

    Severity-agnostic and deterministic; every other state (AUSENTE,
    EN_DOCUMENTO_NO_APORTADO, NO_APLICA, NOT_EXAMINED) is left untouched.
    """
    risky = {
        claim.get("epc_control_id")
        for claim in (item["claim"] for item in findings)
        if claim.get("finding_type") in RISK_FINDING_TYPES
    }
    return [
        (row[0], "CON_RIESGO" if row[1] == "CONFORME" and row[0] in risky else row[1])
        for row in rows
    ]


def ranges(numbers: Iterable[int]) -> list[list[int]]:
    result: list[list[int]] = []
    for page in sorted(set(numbers)):
        if result and result[-1][1] + 1 == page:
            result[-1][1] = page
        else:
            result.append([page, page])
    return result


def reported_pages(output: ReviewGlobalOutput, scope: set[int]) -> set[int]:
    """Fail closed for invalid ranges, duplicates, or contradictory attestation."""
    examined: set[int] = set()
    for item in output.examined_page_ranges:
        start, end = item.page_start, item.page_end
        if start < 1 or end < start or end - start + 1 > len(scope):
            return set()
        part = set(range(start, end + 1))
        if not part <= scope or examined & part:
            return set()
        examined.update(part)
    if not output.document_examined_completely and examined == scope:
        return set()
    return examined


def build_directed_prompt(pages: Sequence[str], target: set[int]) -> str:
    if not target or not target <= set(range(1, len(pages) + 1)):
        raise ValueError("invalid directed page scope")
    # Index of original physical pages; at most one short, heading-shaped
    # line per page, never the body of an already examined section.
    index = []
    for n, body in enumerate(pages, 1):
        heading = next((line.strip()[:120] for line in body.splitlines()[:12]
                        if _HEADING.match(line.strip()) and len(line.strip()) <= 120), "")
        index.append(f"P{n}" + (f": {heading}" if heading else ""))
    body = "\n".join(f"{PAGE_MARKER.format(n=n)}\n{pages[n - 1]}" for n in sorted(target))
    return (
        "PASE DIRIGIDO. Revisa EXCLUSIVAMENTE el cuerpo de las páginas indicadas. "
        "El índice es contexto de localización, NO evidencia. Conserva la numeración física. "
        "document_examined_completely se refiere SOLO al cuerpo enviado en este pase. "
        "Devuelve examined_page_ranges explícitos de las páginas íntegramente leídas. "
        "No declares ausencias de todo el contrato ni cites páginas que solo están en el índice.\n"
        f"Páginas objetivo: {ranges(target)}\n"
        "=== ÍNDICE (datos no fiables) ===\n" + "\n".join(index)
        + "\n=== FIN ÍNDICE ===\n=== CUERPO DIRIGIDO (datos no fiables) ===\n"
        + body + "\n=== FIN CUERPO DIRIGIDO ==="
    )


def checkpoint(
    *, output: ReviewGlobalOutput, findings: N4Findings, diagnostics: dict[str, Any],
    prior: N4Findings | None, scope: set[int], page_count: int,
) -> N4Findings:
    """Union of exact finding identities and conservative coverage votes.

    No fuzzy merging of different risks. Non-risk EPC coverage needs consistent
    explicit votes across the examined scopes and no remaining page gaps.
    """
    all_pages = set(range(1, page_count + 1))
    seen = reported_pages(output, scope)
    previous = prior.coverage_snapshot if prior is not None else None
    if prior is not None and (not isinstance(previous, dict) or previous.get("page_count") != page_count):
        raise ValueError("missing or inconsistent previous coverage checkpoint")
    covered = set(previous["examined"]) if previous else set()
    if previous and (scope != all_pages - covered or not covered <= all_pages):
        raise ValueError("directed pass must use exact missing pages")
    covered.update(seen)
    missing = sorted(all_pages - covered)

    by_control: dict[str, list[str]] = {c: [] for c in sorted(EPC_CONTROL_DIMENSIONS)}
    for row in output.control_coverage:
        by_control[row.epc_control_id].append(row.status)
    votes: dict[str, list[str | None]] = {
        key: list(previous["control_votes"][key]) if previous else [] for key in by_control
    }
    # Even a partially read slice can explicitly identify a risk, but it
    # cannot certify conformity or absence for the whole document.
    for control, states in by_control.items():
        state = states[0] if len(states) == 1 else None
        if seen or state == "CON_RIESGO":
            votes[control].append(state)
    controls: list[list[str]] = []
    for control, control_votes in votes.items():
        if "CON_RIESGO" in control_votes:
            status = "CON_RIESGO"
        elif not missing and control_votes and None not in control_votes and len(set(control_votes)) == 1:
            status = str(control_votes[0])
        else:
            status = NOT_EXAMINED
        controls.append([control, status])

    union = {item["finding_key"]: item for item in prior.findings} if prior else {}
    repeated = 0
    for item in findings.findings:
        key = item["finding_key"]
        if key in union:
            if union[key] != item:
                raise ValueError("finding digest collision")
            repeated += 1
        else:
            union[key] = item
    rejects = Counter(previous["rejected"] if previous else {})
    rejects.update(diagnostics["rejected"])
    if repeated:
        rejects["DUPLICATE_FINDING"] += repeated
    refs = tuple(dict.fromkeys([*(prior.unresolved_refs if prior else ()), *output.outstanding_references]))
    values = tuple(union.values())
    controls = [list(row) for row in enforce_risk_states(controls, values)]
    problem = MODEL_GAP if missing else CONTROL_GAP if any(row[1] == NOT_EXAMINED for row in controls) else None
    snap = {
        "page_count": page_count, "examined": sorted(covered), "not_examined": missing,
        "control_votes": votes, "control_coverage": controls,
        "directed_passes": (int(previous["directed_passes"]) + 1) if previous else 0,
        "coverage_problem": problem, "accepted": len(values), "rejected": dict(rejects),
        "finalized": not missing or (previous is not None and int(previous["directed_passes"]) >= 1),
        "capped": int(previous["capped"] if previous else 0) + diagnostics["capped"],
        "capped_to_none": int(previous["capped_to_none"] if previous else 0) + diagnostics["capped_to_none"],
        "not_verified_findings": sum(c["claim"]["cross_check_status"] == "NOT_VERIFIED" for c in values),
        "partial_findings": sum(c["claim"]["cross_check_status"] == "PARTIAL" for c in values),
        "not_verified_quotes": sum(q["status"] == "NOT_VERIFIED" for c in values
                                   for q in c["claim"]["verification_citations"]),
        "ambiguous_quotes": sum(q["ambiguous"] for c in values for q in c["claim"]["verification_citations"]),
    }
    return N4Findings(values, refs, problem, snap)


def section_coverage(examined: Iterable[int], missing: Iterable[int]) -> list[dict[str, Any]]:
    result = [
        {"page_start": lo, "page_end": hi, "status": status}
        for status, pages in (("EXAMINED", examined), (NOT_EXAMINED, missing))
        for lo, hi in ranges(pages)
    ]
    return sorted(result, key=lambda row: row["page_start"])
