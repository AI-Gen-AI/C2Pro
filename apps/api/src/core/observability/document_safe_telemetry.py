"""Bounded transport payloads for telemetry that is not a document processor."""

from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Any
from uuid import UUID

_NUMERIC = frozenset({
    "args_count", "cost_usd", "latency_ms", "tokens_input", "tokens_output", "tokens_total",
    "coherence.findings_count", "value", "temperature", "max_tokens", "top_p", "top_k",
})
_BOOLS = frozenset({"cached", "requires_ops_review"})
_UUIDS = frozenset({
    "request_id", "tenant_id", "project_id", "run_id", "coherence.tenant_id", "coherence.project_id",
})
_ENUMS = {
    "status": {"success", "error", "ok", "failed"},
    "environment": {"test", "development", "staging", "production"},
    "coherence.alert.severity": {"low", "medium", "high", "critical"},
}
_RUN_TYPES = frozenset({"chain", "llm", "tool", "agent", "retriever", "embedding", "prompt", "chat"})


def safe_run_type(value: str) -> str:
    return value if value in _RUN_TYPES else "chain"


def safe_telemetry(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Discard unknown fields and all free text, even nested under an expected key."""
    result: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        if key in _NUMERIC and (
            type(value) is int and abs(value) <= 10**12
            or type(value) is float and isfinite(value) and abs(value) <= 10**12
        ) or key in _BOOLS and type(value) is bool:
            result[key] = value
        elif key in _UUIDS and isinstance(value, (str, UUID)):
            try:
                result[key] = str(UUID(str(value)))
            except ValueError:
                continue
        elif key in _ENUMS and type(value) is str and value in _ENUMS[key]:
            result[key] = value
        elif key == "model_params" and isinstance(value, dict):
            result[key] = {
                name: item for name, item in value.items()
                if name in {"temperature", "max_tokens", "top_p", "top_k"}
                and type(item) in (int, float) and abs(item) <= 10**12 and isfinite(item)
            }
    return result


def safe_time(value: object) -> str | float | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (float, int)) and not isinstance(value, bool) and abs(value) <= 10**12 and isfinite(value):
        return float(value)
    if isinstance(value, str) and len(value) <= 40:
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            return None
    return None
