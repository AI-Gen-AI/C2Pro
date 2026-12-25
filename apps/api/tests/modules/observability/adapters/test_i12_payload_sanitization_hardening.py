"""
I12 - Payload Sanitization Hardening (RED)
Test Suite ID: TS-I12-OBS-ADP-002
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import pytest

from src.modules.observability.application.ports import LangSmithAdapter


class _MockRun:
    def __init__(self, run_id: UUID, parent_run_id: UUID | None, name: str, run_type: str, inputs: dict) -> None:
        self.id = run_id
        self.parent_run_id = parent_run_id
        self.name = name
        self.run_type = run_type
        self.inputs = inputs
        self.outputs = None
        self.error = None
        self.end_time = None
        self.extra_attrs: dict = {}

    def end(self, outputs=None, error=None, **kwargs) -> None:
        self.outputs = outputs
        self.error = error
        self.end_time = datetime.now()
        self.extra_attrs.update(kwargs)


class _RecordingLangSmithClient:
    def __init__(self) -> None:
        self.last_create_kwargs: dict | None = None

    def create_run(self, name: str, run_type: str, inputs: dict, parent_run_id: UUID | None = None, **kwargs) -> _MockRun:
        self.last_create_kwargs = {
            "name": name,
            "run_type": run_type,
            "inputs": inputs,
            "parent_run_id": parent_run_id,
            **kwargs,
        }
        return _MockRun(run_id=uuid4(), parent_run_id=parent_run_id, name=name, run_type=run_type, inputs=inputs)

    def update_run(self, run, **kwargs) -> None:  # noqa: ANN001
        return None


@pytest.mark.asyncio
async def test_i12_metadata_only_at_sdk_boundary() -> None:
    client = _RecordingLangSmithClient()
    adapter = LangSmithAdapter(langsmith_client=client)
    project = uuid4()
    run = await adapter.start_run(
        name="private-document-canary",
        run_type="external-canary",
        inputs={"project_id": str(project), "events": [{"body": "private-document-canary"}]},
        metadata={"latency_ms": 12, "status": "status-canary", "audit": [{"token": "token-canary"}]},
    )
    assert client.last_create_kwargs is not None
    assert client.last_create_kwargs["name"] == "c2pro.chain"
    assert client.last_create_kwargs["inputs"] == {"project_id": str(project)}
    assert client.last_create_kwargs["metadata"] == {"latency_ms": 12}
    assert "canary" not in str(client.last_create_kwargs)
    await adapter.end_run(
        run,
        outputs={"tokens_output": 18, "reasons": ["private-output-canary"]},
        error={"message": "private-error-canary"},
    )
    assert run.outputs == {"tokens_output": 18}
    assert run.error == {"status": "error"}


@pytest.mark.asyncio
async def test_i12_custom_dataset_label_is_never_sent() -> None:
    client = _RecordingLangSmithClient()
    seen = []
    client.get_dataset_eval_metrics = lambda dataset: seen.append(dataset) or {}
    adapter = LangSmithAdapter(langsmith_client=client)
    assert await adapter.get_dataset_eval_metrics("document-title-canary") == {
        "recent_metrics": {}, "baseline_metrics": {},
    }
    assert seen == []
    await adapter.get_dataset_eval_metrics("c2pro_metrics")
    assert seen == ["c2pro_metrics"]
