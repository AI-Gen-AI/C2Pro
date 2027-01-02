"""Conservative relative completion observations, never a legal determination."""
from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from typing import Any

BASIS = "RELATIVE_TO_COMMENCEMENT"
_DATE = r"(?:\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+20\d{2}|20\d{2}-\d{2}-\d{2})"
START_PATTERN = re.compile(
    r'["“]Commencement\s+Date["”]\s+means\s+(?:the\s+date\s+on\s+which[^.!?]{1,350}?which\s+the\s+Parties\s+have\s+agreed\s+shall\s+be\s+)?'
    + rf"(?P<date>{_DATE})\s*\.", re.I,
)
DURATION_PATTERN = re.compile(
    r"\bThe\s+Contractor\s+shall\s+complete\s+(?:the\s+whole\s+of\s+)?the\s+Works\b"
    r"(?P<between>[^.!?]{0,350}?)"
    r"\bwithin\s+(?:(?P<words>[a-zA-Z -]{1,70})\s*\(\s*(?P<parenthesized>[0-9]{1,4})\s*\)|(?P<plain>[0-9]{1,4}))"
    r"\s+(?:calendar\s+)?days\s+from\s+the\s+Commencement\s+Date\s*\.", re.I,
)
# Texto admitido entre «the Works» y «within». Es una lista blanca a propósito: solo pasa lo que no
# puede acotar el alcance. Cualquier otra cosa se abstiene, porque un plazo parcial («for Lot A», «for
# Building A», «relating to the access road») o condicional («if the permit is granted», «upon receipt
# of the required permit») fija el plazo de una parte o de un supuesto, no el del conjunto, y
# compararlo con el Taking-Over general afirmaría un retraso contractual que el contrato no dice.
# Enumerar palabras prohibidas no basta: siempre queda una formulación fuera.
_GLOBAL_BETWEEN = frozenset(
    {
        "",
        "as a whole",
        "in its entirety",
        "taken as a whole",
        "including the passing of all tests so as to be entitled to the taking-over certificate",
    }
)


def _global_scope(between: str) -> bool:
    """True only when the text between «the Works» and «within» cannot narrow the scope."""
    text = " ".join(between.lower().replace(",", " ").split()).strip(" .;:")
    return text in _GLOBAL_BETWEEN
_QUALIFIED = re.compile(r"\b(?:except|unless|not|subject\s+to|provided\s+that|notwithstanding|however|but)\b", re.I)
_SMALL = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _words(value: int) -> str:
    if value < 20:
        return _SMALL[value]
    if value < 100:
        return _TENS[value // 10] + (" " + _words(value % 10) if value % 10 else "")
    divisor, scale = (1000, "thousand") if value >= 1000 else (100, "hundred")
    return _words(value // divisor) + " " + scale + (" " + _words(value % divisor) if value % divisor else "")


def commencement(quote: str) -> date | None:
    match = START_PATTERN.fullmatch(quote.strip())
    if match is None or _QUALIFIED.search(quote):
        return None
    value = match.group("date")
    try:
        if "-" in value:
            return date.fromisoformat(value)
        day, month, year = value.split()
        index = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december").index(month.lower()) + 1
        return date(int(year), index, int(day))
    except ValueError:
        return None


def completion_days(quote: str) -> int | None:
    match = DURATION_PATTERN.fullmatch(quote.strip())
    if match is None or _QUALIFIED.search(quote):
        return None
    if not _global_scope(match.group("between") or ""):
        return None
    days = int(match.group("parenthesized") or match.group("plain"))
    if not 1 <= days <= 9999:
        return None
    words = match.group("words")
    if words and " ".join(w for w in re.split(r"[-\s]+", words.lower().strip()) if w != "and") != _words(days):
        return None
    return days


def relative_parts(item: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Check shape and arithmetic before persisting or displaying any observation."""
    sources = item.get("sources")
    values = item.get("compared_values") or {}
    if not isinstance(sources, (list, tuple)) or not isinstance(values, dict):
        return None
    if not all(isinstance(s, dict) for s in sources):
        return None
    quotes = [s for s in sources if s.get("role") == "verified_document_quote"]
    rows = [s for s in sources if s.get("role") == "original_source_row"]
    relative = values.get("deadline_basis") == BASIS
    if not relative and any(k in values for k in ("deadline_basis", "commencement_date", "duration_days")):
        return None
    if len(rows) != 1 or len(quotes) != (2 if relative else 1) or len(sources) != len(quotes) + 1:
        return None
    row = rows[0]
    if not relative:
        return quotes, row
    if item.get("rule_id") != "DET-CRS-SCHDEAD" or row.get("family") != "schedule":
        return None
    if len({(q.get("document_id"), q.get("revision_id")) for q in quotes}) != 1:
        return None
    if not all(q.get("document_id") and q.get("revision_id") and q.get("source_locator") for q in quotes):
        return None
    if quotes[0]["document_id"] == row.get("document_id") or quotes[0]["source_locator"] == quotes[1]["source_locator"]:
        return None
    for q in quotes:
        raw = q.get("source_quote")
        if (not str(q["source_locator"]).startswith("chunk:") or not isinstance(raw, str)
                or hashlib.sha256(raw.encode("utf-8")).hexdigest() != q.get("source_quote_sha256")):
            return None
    starts = [d for q in quotes if (d := commencement(str(q.get("source_quote") or ""))) is not None]
    durations = [n for q in quotes if (n := completion_days(str(q.get("source_quote") or ""))) is not None]
    if len(starts) != 1 or len(durations) != 1:
        return None
    try:
        deadline = starts[0] + timedelta(days=durations[0])
        finish = date.fromisoformat(str(values["planned_finish"]))
        expected = (starts[0].isoformat(), durations[0], deadline.isoformat(), (finish - deadline).days)
        observed = tuple(values.get(k) for k in ("commencement_date", "duration_days", "contract_deadline", "overrun_days"))
        if observed != expected or finish <= deadline:
            return None
    except (ValueError, KeyError, OverflowError):
        return None
    return quotes, row


def taking_over_milestone(task: object) -> bool:
    return bool(re.fullmatch(r"(?:taking[-\s]+over(?:\s+certificate)?|final\s+handover)", str(task or "").strip(), re.I))

def relative_row_matches(item: dict[str, Any], row: dict[str, Any]) -> bool:
    if item.get("compared_values", {}).get("deadline_basis") != BASIS:
        return True
    payload = row.get("payload")
    if row.get("family") != "schedule" or not isinstance(payload, dict) or payload.get("kind") != "activity":
        return False
    finish = str(payload.get("end_date") or "")
    return (taking_over_milestone(payload.get("task"))
            and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?", finish))
            and finish[:10] == item["compared_values"].get("planned_finish"))
