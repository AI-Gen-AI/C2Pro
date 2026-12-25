"""Sentry network envelopes are allowlisted at the SDK boundary."""

from uuid import uuid4

import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from src.core.observability import monitoring


class _RecordingTransport(Transport):
    def __init__(self, events: list[dict]):
        super().__init__()
        self.events = events

    def capture_envelope(self, envelope: Envelope) -> None:
        for item in envelope.items:
            if item.type in {"event", "transaction"} and isinstance(item.payload.json, dict):
                self.events.append(item.payload.json)


def test_real_sentry_sdk_emits_metadata_only_error_and_transaction(monkeypatch):
    events = []
    with sentry_sdk.new_scope() as scope:
        def init(**kwargs):
            scope.set_client(sentry_sdk.Client(**kwargs, transport=_RecordingTransport(events)))

        monkeypatch.setattr(monitoring.sentry_sdk, "init", init)
        monitoring.init_sentry("https://example@sentry.invalid/1", "test", traces_sample_rate=1.0)
        event_id = uuid4().hex
        sentry_sdk.capture_event({
            "event_id": event_id, "level": "error", "message": "message-canary",
            "request": {"data": "document-body-canary", "headers": {"Cookie": "secret-canary"}},
            "exception": {"values": [{"value": "exception-canary"}]},
            "extra": {"prompt": "prompt-canary"},
        })
        with scope.start_transaction(name="transaction-canary"):
            with sentry_sdk.start_span(name="span-canary"):
                pass
    error = next(event for event in events if event.get("event_id") == event_id)
    transaction = next(event for event in events if event.get("type") == "transaction")
    assert error["level"] == "error"
    assert transaction["transaction"] == "c2pro.api" and transaction["spans"] == []
    assert "canary" not in str(events)
