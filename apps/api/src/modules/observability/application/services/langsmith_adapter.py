"""
I12 Observability LangSmith Adapter Service
Test Suite IDs: TS-I12-OBS-APP-001, TS-I12-OBS-APP-004, TS-I12-OBS-ADP-001
"""

from typing import Any
from uuid import UUID

from src.core.observability.document_safe_telemetry import safe_run_type, safe_telemetry
from src.modules.observability.domain.entities import EvalMetricResult
from src.modules.observability.ports.langsmith_gateway import (
    ILangSmithGateway,
    LangSmithClientSDKProtocol,
    LangSmithRunProtocol,
)

_RECENT_METRICS_KEY = "recent_metrics"
_BASELINE_METRICS_KEY = "baseline_metrics"
_EVAL_DATASET = "c2pro_metrics"
_EVAL_METRICS = frozenset({"precision", "recall", "accuracy", "f1", "faithfulness", "groundedness"})


class LangSmithAdapter(ILangSmithGateway):
    """Async-friendly wrapper over LangSmith SDK with metadata-only egress."""

    def __init__(self, langsmith_client: LangSmithClientSDKProtocol):
        self.client = langsmith_client

    async def start_run(
        self,
        name: str,  # noqa: ARG002 - caller label must not reach telemetry
        run_type: str,
        inputs: dict[str, Any],
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LangSmithRunProtocol:
        safe_inputs = safe_telemetry(inputs)
        safe_metadata = safe_telemetry(metadata)
        return self._create_run_once(
            name=f"c2pro.{safe_run_type(run_type)}",
            run_type=safe_run_type(run_type),
            inputs=safe_inputs,
            parent_run_id=parent_run_id,
            metadata=safe_metadata,
        )

    def _create_run_once(
        self,
        name: str,
        run_type: str,
        inputs: dict[str, Any],
        parent_run_id: UUID | None,
        metadata: dict[str, Any],
    ) -> LangSmithRunProtocol:
        return self.client.create_run(
            name=name,
            run_type=run_type,
            inputs=inputs,
            parent_run_id=parent_run_id,
            metadata=metadata,
        )

    async def end_run(
        self,
        run: LangSmithRunProtocol,
        outputs: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ARG002 - not a wire payload
    ) -> None:
        run.end(outputs=safe_telemetry(outputs), error={"status": "error"} if error else None)

    async def log_eval_result(
        self, dataset_name: str, eval_result: EvalMetricResult, run_id: UUID,  # noqa: ARG002
    ) -> None:
        self.client.update_run(
            run_id,
            dataset_name=_EVAL_DATASET,
            outputs={
                "metric_name": eval_result.metric_name if eval_result.metric_name in _EVAL_METRICS else "other",
                **safe_telemetry({"value": eval_result.value}),
            },
        )

    async def get_dataset_eval_metrics(self, dataset_name: str) -> dict[str, dict[str, float]]:
        # No request-derived dataset name may become an outgoing SDK parameter.
        if dataset_name != _EVAL_DATASET:
            return _empty_metrics_payload()
        fetch = getattr(self.client, "get_dataset_eval_metrics", None)
        if not callable(fetch):
            return _empty_metrics_payload()

        payload = fetch(_EVAL_DATASET)
        if not isinstance(payload, dict):
            return _empty_metrics_payload()

        recent_metrics = _normalize_metric_map(payload.get(_RECENT_METRICS_KEY))
        baseline_metrics = _normalize_metric_map(payload.get(_BASELINE_METRICS_KEY))
        return {
            _RECENT_METRICS_KEY: recent_metrics,
            _BASELINE_METRICS_KEY: baseline_metrics,
        }


def _normalize_metric_map(value: object) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}

    normalized: dict[str, float] = {}
    for key, metric_value in value.items():
        if not isinstance(key, str):
            return {}
        if isinstance(metric_value, bool) or not isinstance(metric_value, int | float):
            return {}
        normalized[key] = float(metric_value)
    return normalized


def _empty_metrics_payload() -> dict[str, dict[str, float]]:
    return {
        _RECENT_METRICS_KEY: {},
        _BASELINE_METRICS_KEY: {},
    }
