"""Read the private WP3 evaluation JSON without invoking product or providers."""

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .budget import money
from .oracle import private_file
from .scoring import Citation, Finding, Presence, coverage_presence

CONTROL_IDS = frozenset(f"EPC-{n:02}" for n in range(1, 21))


@dataclass(frozen=True, repr=False)
class JsonRun:
    experiment_id: str
    document_id: str
    project_id: str
    revision_id: str
    run_id: str
    profile: str
    ordinal: int
    complete: bool
    coverage: tuple[tuple[str, str], ...]
    findings: tuple[Finding, ...]
    cost_usd: Decimal
    seconds: float
    rejected: int
    capped: int


def _str(v: object) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError("missing string")
    return v


def _int(v: object) -> int:
    if type(v) is not int or v < 0:
        raise ValueError("invalid count")
    return v


def _bool(v: object) -> bool:
    if type(v) is not bool:
        raise ValueError("invalid boolean")
    return v


def _list(v: object) -> list:
    if not isinstance(v, list):
        raise TypeError("invalid list")
    return v


def _coverage(raw: object) -> tuple[tuple[str, str], ...]:
    rows = []
    seen = set()
    for item in _list(raw):
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("invalid coverage row")
        key, status = map(_str, item)
        if key not in CONTROL_IDS or key in seen:
            raise ValueError("unknown or duplicate coverage control")
        coverage_presence(status)
        seen.add(key)
        rows.append((key, status))
    return tuple(rows)


def _finding(raw: dict) -> Finding:
    control = raw["epc_control_id"]
    if control is not None and control not in CONTROL_IDS:
        raise ValueError("invalid finding control")
    kind = _str(raw["finding_type"])
    severity = _str(raw["severity"])
    if severity not in {"CRITICA", "ALTA", "MEDIA", "BAJA", "NINGUNA"}:
        raise ValueError("invalid severity")
    citations = []
    for c in _list(raw["citations"]):
        page = c["page"]
        if page is not None and _int(page) < 1:
            raise ValueError("invalid physical page")
        citations.append(
            Citation(_str(c["text"]), _bool(c["verified"]), c["clause"] or "", page)
        )
    return Finding(
        _str(raw["finding_id"]),
        control,
        Presence.ABSENT if kind == "AUSENCIA" else Presence.PRESENT,
        severity == "CRITICA",
        tuple(citations),
        title=raw.get("title", ""),
        description=raw.get("analysis", ""),
    )


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def read_run(path: Path, private_root: Path) -> JsonRun:
    """Strict reader for the proposed producer envelope; never emit private contents."""
    try:
        raw = json.loads(
            private_file(path, private_root).read_text(encoding="utf-8"),
            object_pairs_hook=_unique_pairs,
            parse_float=Decimal,
        )
        if raw["schema"] != "review_eval_run/v1" or raw["engine"] != "review_global_v1":
            raise ValueError("unsupported schema or engine")
        diag = raw["diagnostics"]
        coverage = _coverage(diag["control_coverage"])
        findings = tuple(_finding(item) for item in _list(raw["findings"]))
        if len({f.key for f in findings}) != len(findings):
            raise ValueError("duplicate finding")
        ordinal = _int(raw["ordinal"])
        if ordinal < 1:
            raise ValueError("invalid run ordinal")
        cost = money(Decimal(str(raw["settled_cost_usd"])))
        latency_ms = _int(raw["latency_ms"])
        complete = (
            _bool(raw["complete"])
            and _bool(diag["document_examined_completely"])
            and diag["coverage_problem"] is None
            and {key for key, _ in coverage} == CONTROL_IDS
            and _int(raw["open_reservations"]) == 0
        )
        return JsonRun(
            _str(raw["experiment_id"]),
            _str(raw["document_id"]),
            _str(raw["project_id"]),
            _str(raw["revision_id"]),
            _str(raw["run_id"]),
            _str(raw["profile"]),
            ordinal,
            complete,
            coverage,
            findings,
            cost,
            latency_ms / 1000,
            sum(_int(v) for v in diag["rejected"].values()),
            _int(diag["capped"]) + _int(diag["capped_to_none"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        raise ValueError("invalid private review_eval_run JSON") from None
