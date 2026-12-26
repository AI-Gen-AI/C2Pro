"""
I12 - Dataset Metrics Retrieval Contract (RED)
Test Suite ID: TS-I12-OBS-APP-004
"""

from __future__ import annotations

import pytest

from src.modules.observability.application.ports import LangSmithAdapter


class _MockLangSmithClientForMetrics:
    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.calls: list[str] = []

    def get_dataset_eval_metrics(self, dataset_name: str) -> object:
        self.calls.append(dataset_name)
        return self.payload


@pytest.mark.asyncio
async def test_i12_get_dataset_eval_metrics_returns_recent_and_baseline_red() -> None:
    """
    TS-I12-OBS-APP-004:
    adapter must return a normalized metrics payload with recent/baseline keys.
    """
    adapter = LangSmithAdapter(
        langsmith_client=_MockLangSmithClientForMetrics(
            payload={
                "recent_metrics": {"recall": 0.87, "groundedness": 0.91},
                "baseline_metrics": {"recall": 0.90, "groundedness": 0.93},
            }
        )
    )

    metrics = await adapter.get_dataset_eval_metrics("c2pro_metrics")

    assert metrics == {
        "recent_metrics": {"recall": 0.87, "groundedness": 0.91},
        "baseline_metrics": {"recall": 0.90, "groundedness": 0.93},
    }


@pytest.mark.asyncio
async def test_i12_get_dataset_eval_metrics_fills_missing_keys_with_empty_maps_red() -> None:
    """
    TS-I12-OBS-APP-004:
    missing top-level keys must be normalized to empty dicts, not exceptions.
    """
    adapter = LangSmithAdapter(
        langsmith_client=_MockLangSmithClientForMetrics(payload={"recent_metrics": {"recall": 0.87}})
    )

    metrics = await adapter.get_dataset_eval_metrics("c2pro_metrics")

    assert metrics["recent_metrics"] == {"recall": 0.87}
    assert metrics["baseline_metrics"] == {}


@pytest.mark.asyncio
async def test_i12_get_dataset_eval_metrics_sanitizes_malformed_payload_red() -> None:
    """
    TS-I12-OBS-APP-004:
    malformed payloads must be sanitized to empty metric maps.
    """
    adapter = LangSmithAdapter(
        langsmith_client=_MockLangSmithClientForMetrics(
            payload={
                "recent_metrics": {"recall": "0.87", "bad_nested": {"x": 1}},
                "baseline_metrics": None,
            }
        )
    )

    metrics = await adapter.get_dataset_eval_metrics("c2pro_metrics")

    assert metrics == {
        "recent_metrics": {},
        "baseline_metrics": {},
    }


@pytest.mark.asyncio
async def test_i12_get_dataset_eval_metrics_rejects_unapproved_dataset_without_calling_sdk() -> None:
    client = _MockLangSmithClientForMetrics(payload={"recent_metrics": {"recall": 1.0}})
    adapter = LangSmithAdapter(langsmith_client=client)

    assert await adapter.get_dataset_eval_metrics("unapproved-dataset-input") == {
        "recent_metrics": {},
        "baseline_metrics": {},
    }
    assert client.calls == []
    assert await adapter.get_dataset_eval_metrics("c2pro_metrics") == {
        "recent_metrics": {"recall": 1.0},
        "baseline_metrics": {},
    }
    assert client.calls == ["c2pro_metrics"]
