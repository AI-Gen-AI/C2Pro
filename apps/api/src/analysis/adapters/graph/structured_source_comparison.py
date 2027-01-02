"""Source-bound provisional EPC comparisons: canonical XLSX rows vs verified N4 quotes.

No LLM calls, unapproved baseline promotion, scored conflicts, or cross-tenant reads.
All findings have both original revision-bound sources and row/quote locators.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from src.analysis.adapters.graph.source_clause_evidence import OM_SCOPE_EXCLUSION_PATTERN
from src.analysis.domain.contracts import DocumentArtifact
from src.analysis.domain.relative_deadline import (
    BASIS,
    commencement,
    completion_days,
    taking_over_milestone,
)
from src.coherence.cross_document.comparators import (
    budget_exceeds_contract,
    schedule_overruns_deadline,
)
from src.coherence.cross_document.findings import CrossDocFinding, CrossDocProvisional
from src.coherence.cross_document.inputs import (
    BASIS_SOURCE_OBSERVED,
    DATE_KIND_CONTRACT_COMPLETION,
    DATE_KIND_SCHEDULE_FINISH,
    DatedSource,
    ProjectCrossDocInputs,
)

_ISO = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
_CURRENCY = re.compile(r"(EUR|USD|GBP|€|\$|£)\s*(\d[\d,.]*)", re.IGNORECASE)
_COMPLETION = re.compile(
    r"(?:contractual\s+completion|completion\s+(?:date|deadline)|"
    r"fecha\s+(?:(?:límite\s+)?de\s+)?(?:finalización|terminación)|"
    r"shall\s+(?:achieve|reach)\s+completion|complete\s+(?:the\s+works|commissioning))",
    re.IGNORECASE,
)
_PRICE = re.compile(r"(?:contract\s+(?:price|sum|value)|total\s+contract\s+value|"
    r"precio\s+del\s+contrato|importe\s+del\s+contrato|valor\s+del\s+contrato)", re.IGNORECASE)
_OM_BUDGET = re.compile(
    r"^\s*(?:operations?\s*(?:and|&)\s*maintenance|O\s*&\s*M)\s+"
    r"(?:year\s+\d+|after\s+(?:the\s+)?(?:taking[-\s]+over|handover)|post[-\s]+handover)\b",
    re.IGNORECASE,
)
_SCOPE_EXCEPTION = re.compile(
    r"\b(?:except|unless|not|subject\s+to|provided\s+that|notwithstanding|however|but)\b",
    re.IGNORECASE,
)
_SPEC_MILESTONES = ("factory acceptance", "site acceptance", "commissioning", "performance test",
                    "pruebas de aceptación en fábrica", "puesta en marcha", "pruebas de rendimiento")
_CODES = {"€": "EUR", "$": "USD", "£": "GBP", "EURO": "EUR", "EUROS": "EUR" }
_DATE_ES = re.compile(
    r"\b(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|setiembre|octubre|noviembre|diciembre)\s+de\s+(20\d{2})\b",
    re.IGNORECASE,
)
_MONTH_ES = {month: n for n, month in enumerate(
    ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
     "septiembre", "octubre", "noviembre", "diciembre"), 1)}
_MONTH_ES["setiembre"] = 9
_CURRENCY_AFTER = re.compile(r"(\d[\d,.]*)\s*(euros?|EUR|USD|GBP|€|\$|£)\b", re.IGNORECASE)


def _source_row(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Accept only a content-hash-valid row from an immutable canonical revision."""
    family = str(row.get("family") or "")
    raw = row.get("payload")
    if family not in {"budget", "schedule"} or not isinstance(raw, dict):
        return None
    doc, rev, loc = (str(row.get(k) or "") for k in ("document_id", "revision_id", "source_locator"))
    blob, checksum = (str(row.get(k) or "") for k in ("blob_hash", "unit_sha256"))
    if not all((doc, rev, loc)) or not re.fullmatch(r"[0-9a-f]{64}", blob):
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        return None
    canonical = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != checksum:
        return None
    if raw.get("source_locator") != loc:
        return None
    return {
        "family": family,
        "document_id": doc,
        "revision_id": rev,
        "source_locator": loc,
        "blob_sha256": blob,
        "unit_sha256": checksum,
        "payload": raw,
    }


def _quoted_risks(artifacts: list[DocumentArtifact], *, technical: bool = False) -> list[dict[str, Any]]:
    result = []
    for artifact in artifacts:
        doc_type = artifact.doc_type.lower()
        if technical and doc_type not in {"technical", "technical_spec", "technical_specification", "specification"}:
            continue
        if not technical and doc_type != "contract":
            continue
        if not artifact.document_revision_id:
            continue
        for risk in artifact.extracted_risks:
            quote = risk.source_quote
            if risk.source_quote_status != "VERIFIED" or not quote:
                continue
            quote_hash = hashlib.sha256(quote.encode()).hexdigest()
            clause = risk.clause_ref or ""
            # The model's clause label is NOT an authority: retain it only if
            # the number is visible verbatim in the original verified quote.
            labelled = bool(clause and re.search(
                r"(?<![0-9.])" + re.escape(clause) + r"(?![0-9.])", quote
            ))
            result.append({
                "document_id": artifact.document_id,
                "revision_id": artifact.document_revision_id,
                "source_locator": clause if labelled else "verified-quote:" + quote_hash[:16],
                "source_quote": quote,
                "source_quote_sha256": quote_hash,
            })
    return result


def _literal_observations(
    artifacts: list[DocumentArtifact], source_quotes: list[dict[str, Any]],
    *, technical: bool,
) -> list[dict[str, Any]]:
    """Only quotes belonging to a TRUSTED artifact loaded for this graph run."""
    trusted = {
        (str(a.document_id), str(a.document_revision_id), a.doc_type.lower())
        for a in artifacts if a.document_revision_id
    }
    result = []
    for src in source_quotes:
        kind = str(src.get("doc_type") or "").lower()
        if technical != (kind in {"technical", "technical_spec", "technical_specification", "specification"}):
            continue
        if (str(src.get("document_id")), str(src.get("revision_id")), kind) not in trusted:
            continue
        quote = src.get("source_quote")
        digest = src.get("source_quote_sha256")
        locator = src.get("source_locator")
        if not isinstance(quote, str) or not isinstance(digest, str) or not isinstance(locator, str):
            continue
        if not locator.startswith("chunk:") or hashlib.sha256(quote.encode("utf-8")).hexdigest() != digest:
            continue
        result.append({
            "document_id": str(src["document_id"]),
            "revision_id": str(src["revision_id"]),
            "source_locator": locator,
            "source_quote": quote,
            "source_quote_sha256": digest,
        })
    return result


def _date_from_quote(quote: str) -> str | None:
    dates = set(_ISO.findall(quote))
    for day, month, year in _DATE_ES.findall(quote):
        try:
            dates.add(date(int(year), _MONTH_ES[month.lower()], int(day)).isoformat())
        except ValueError:
            return None
    if len(dates) != 1:
        return None
    value = next(iter(dates))
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _row_date(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?", text):
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _amount(text: str) -> tuple[float, str] | None:
    matches = [(curr, val) for curr, val in _CURRENCY.findall(text)]
    matches += [(curr, val) for val, curr in _CURRENCY_AFTER.findall(text)]
    if len(matches) != 1:
        return None
    currency, amount = matches[0]
    amount = amount.strip(".,")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", amount):
        decimal = amount.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?", amount):
        decimal = amount.replace(",", "")
    elif re.fullmatch(r"\d+(?:[,.]\d{1,2})?", amount):
        decimal = amount.replace(",", ".")
    else:
        return None  # Ambiguous number/decimal convention: do not compare.
    try:
        return float(Decimal(decimal)), _CODES.get(currency.upper(), currency.upper())
    except InvalidOperation:
        return None


def _finding(rule: str, summary: str, contract: dict[str, Any], row: dict[str, Any],
             *, values: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": rule,
        "state": "PROVISIONAL",
        "reason": "SOURCE_OBSERVED_NOT_APPROVED_BASELINE",
        "summary": summary,
        "compared_values": dict(values),
        "sources": [
            {**contract, "role": "verified_document_quote"},
            {
                "family": row["family"], "document_id": row["document_id"],
                "revision_id": row["revision_id"], "source_locator": row["source_locator"],
                "blob_sha256": row["blob_sha256"], "unit_sha256": row["unit_sha256"],
                "role": "original_source_row",
            },
        ],
        "scored": False,
        "requires_human_review": True,
    }


def _relative_completion_finding(
    artifacts: list[DocumentArtifact], quotes: list[dict[str, Any]],
    schedule: list[dict[str, Any]],
) -> dict[str, Any] | None:
    contracts = {(str(a.document_id), str(a.document_revision_id)) for a in artifacts
                 if a.doc_type.lower() == "contract" and a.document_revision_id}
    schedules = {(r["document_id"], r["revision_id"]) for r in schedule}
    if len(contracts) != 1 or len(schedules) != 1:
        return None
    starts = [(q, d) for q in quotes if (d := commencement(q["source_quote"])) is not None]
    durations = [(q, n) for q in quotes if (n := completion_days(q["source_quote"])) is not None]
    if len({d for _, d in starts}) != 1 or len({n for _, n in durations}) != 1:
        return None
    start_quote, start = min(starts, key=lambda x: x[0]["source_locator"])
    duration_quote, days = min(durations, key=lambda x: x[0]["source_locator"])
    if (start_quote["document_id"], start_quote["revision_id"]) != (duration_quote["document_id"], duration_quote["revision_id"]):
        return None
    milestones = [r for r in schedule if taking_over_milestone(r["payload"].get("task"))]
    if len(milestones) != 1 or (finish := _row_date(milestones[0]["payload"].get("end_date"))) is None:
        return None
    deadline = start + timedelta(days=days)
    overrun = (date.fromisoformat(finish) - deadline).days
    if overrun <= 0:
        return None
    finding = _finding("DET-CRS-SCHDEAD",
        f"Taking-Over planned for {finish} exceeds the derived contractual deadline {deadline} by {overrun} days; confirm the commencement and calendar-day convention.",
        duration_quote, milestones[0], values={"deadline_basis": BASIS, "commencement_date": start.isoformat(),
        "duration_days": days, "contract_deadline": deadline.isoformat(), "planned_finish": finish,
        "overrun_days": overrun})
    finding["sources"].insert(0, {**start_quote, "role": "verified_document_quote"})
    return finding


def compare_original_source_rows(
    artifacts: list[DocumentArtifact],
    units: list[dict[str, Any]],
    source_quotes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return explicit provisional deviations, never canonical Coherence Score signals."""
    rows = [good for unit in units if (good := _source_row(unit)) is not None]
    schedule = [row for row in rows if row["family"] == "schedule" and row["payload"].get("kind") == "activity"]
    budget = [row for row in rows if row["family"] == "budget" and row["payload"].get("kind") == "declared_total"]
    findings: list[dict[str, Any]] = []
    reasons: list[str] = []
    contract_quotes = (
        _quoted_risks(artifacts)
        + _literal_observations(artifacts, source_quotes or [], technical=False)
    )

    deadlines = [
        (src, parsed) for src in contract_quotes
        if _COMPLETION.search(src["source_quote"])
        if (parsed := _date_from_quote(src["source_quote"])) is not None
    ]
    if schedule and len({d for _, d in deadlines}) == 1 and deadlines:
        schedule_dates = [(row, _row_date(row["payload"].get("end_date"))) for row in schedule]
        if all(dt is not None for _, dt in schedule_dates):
            finish_row, finish = max(schedule_dates, key=lambda pair: pair[1] or "")
            contract, deadline = deadlines[0]
            comparison = schedule_overruns_deadline(ProjectCrossDocInputs(
                contract_completion=DatedSource(
                    kind=DATE_KIND_CONTRACT_COMPLETION, value=deadline,
                    document_id=contract["document_id"], revision_id=contract["revision_id"],
                    locator=contract["source_locator"],
                ),
                schedule_finish=DatedSource(
                    kind=DATE_KIND_SCHEDULE_FINISH, value=finish,
                    document_id=finish_row["document_id"], revision_id=finish_row["revision_id"],
                    locator=finish_row["source_locator"], basis=BASIS_SOURCE_OBSERVED,
                ),
            ))
            if isinstance(comparison, CrossDocProvisional):
                findings.append(_finding(comparison.rule_id, comparison.summary, contract, finish_row,
                                         values={"contract_deadline": deadline, "planned_finish": finish,
                                                 "overrun_days": int(comparison.delta)}))
        else:
            reasons.append("SCHEDULE_DATE_UNASSESSED")
    else:
        relative = _relative_completion_finding(artifacts, _literal_observations(artifacts, source_quotes or [], technical=False), schedule) if not deadlines else None
        if relative is not None:
            findings.append(relative)
        else:
            reasons.append("CONTRACT_COMPLETION_OR_SCHEDULE_NOT_UNAMBIGUOUS")

    contract_prices = [
        (src, amount) for src in contract_quotes if _PRICE.search(src["source_quote"])
        if (amount := _amount(src["source_quote"])) is not None
    ]
    if len(budget) == 1 and len({val for _, val in contract_prices}) == 1 and contract_prices:
        budget_row = budget[0]
        payload = budget_row["payload"]
        try:
            total = float(Decimal(str(payload["total"])))
        except (InvalidOperation, ValueError, TypeError, KeyError):
            total = None
        currency = str(payload.get("currency") or "").upper().strip()
        contract, (price, contract_currency) = contract_prices[0]
        if total is not None and currency and currency == contract_currency:
            finding = budget_exceeds_contract(ProjectCrossDocInputs(
                contract_total=price, budget_total=total,
                contract_currencies=frozenset({contract_currency}),
                budget_currencies=frozenset({currency}),
            ))
            if isinstance(finding, CrossDocFinding):
                findings.append(_finding(finding.rule_id, finding.summary, contract, budget_row,
                                         values={"contract_price": price, "budget_declared_total": total,
                                                 "currency": currency, "difference": total - price}))
        else:
            reasons.append("BUDGET_CURRENCY_OR_TOTAL_UNASSESSED")
    else:
        reasons.append("CONTRACT_PRICE_OR_BUDGET_TOTAL_NOT_UNAMBIGUOUS")

    # A priced operational service may fall outside the construction scope.
    # This is a candidate for human review, never a confirmed scope/legal finding.
    exclusions = [src for src in contract_quotes
                  if OM_SCOPE_EXCLUSION_PATTERN.search(src["source_quote"])
                  and not _SCOPE_EXCEPTION.search(src["source_quote"])]
    if len({(src["document_id"], src["revision_id"]) for src in exclusions}) == 1:
        exclusion = min(exclusions, key=lambda src: (src["source_locator"], src["source_quote"]))
        for row in rows:
            payload = row["payload"]
            item = str(payload.get("item") or "")
            if (row["family"] != "budget" or payload.get("kind") not in {"line_item", "budget_line"}
                    or not _OM_BUDGET.search(item)):
                continue
            try:
                scope_amount = Decimal(str(payload.get("total")))
                currency = str(payload.get("currency") or "").strip().upper()
                if not scope_amount.is_finite() or scope_amount <= 0 or currency not in {"EUR", "USD", "GBP"}:
                    continue
                numeric_amount = float(scope_amount)
                if numeric_amount == float("inf"):
                    continue
            except (InvalidOperation, ValueError, OverflowError):
                continue
            findings.append(_finding(
                "SCOPE-OM-EXCLUSION-VS-BUDGET",
                "Potential out-of-scope O&M budget line; contract excludes post-handover O&M. "
                "Confirm the service period and any contractual exceptions.",
                exclusion, row, values={"budget_item": item, "budget_amount": numeric_amount,
                                         "currency": currency},
            ))

    # Specification-specific milestone conflicts: require a verified quote,
    # identical named activity in a source row and an unambiguous explicit date.
    specs = (
        _quoted_risks(artifacts, technical=True)
        + _literal_observations(artifacts, source_quotes or [], technical=True)
    )
    for spec in specs:
        quote = spec["source_quote"].lower()
        spec_deadline = _date_from_quote(spec["source_quote"])
        if spec_deadline is None or not any(mark in quote for mark in
            ("no later than", " by ", "a más tardar", "antes del", "no después del")):
            continue
        names = [name for name in _SPEC_MILESTONES if name in quote]
        if len(names) != 1:
            continue
        for row in schedule:
            task = str(row["payload"].get("task") or "").lower()
            finish = _row_date(row["payload"].get("end_date"))
            if names[0] not in task or finish is None or finish <= spec_deadline:
                continue
            findings.append(_finding(
                "SPEC-MILESTONE-VS-SCHEDULE",
                names[0] + " planned for " + finish + " after specification deadline " + spec_deadline,
                spec, row,
                values={"technical_deadline": spec_deadline, "planned_finish": finish,
                        "overrun_days": (date.fromisoformat(finish) - date.fromisoformat(spec_deadline)).days},
            ))
    return {
        "findings": findings,
        "not_assessed_reasons": sorted(set(reasons)),
        "source_rows_verified": len(rows),
        "scoring_policy": "provisional_only_not_scored",
    }
