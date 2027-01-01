# apps/api/tests/unit/core/observability/test_sentry_alerts.py
import uuid
from unittest.mock import MagicMock, patch

from src.core.observability.sentry_alerts import record_auth_failure


def test_record_auth_failure_sends_event_when_dsn_is_set(monkeypatch):
    """
    Verify that record_auth_failure sends a correctly structured event to Sentry
    when the SENTRY_DSN is configured.
    """
    # Mock settings
    mock_settings = MagicMock()
    mock_settings.sentry_dsn = "https://dummy_dsn@sentry.io/12345"
    monkeypatch.setattr("src.core.observability.sentry_alerts.settings", mock_settings)

    with patch("src.core.observability.sentry_alerts.sentry_sdk.capture_event") as capture:
        record_auth_failure(
            reason_code="reason-canary",
            tenant_id=uuid.uuid4(),
            path="/document-path-canary",
            ip="127.0.0.1",
        )
    capture.assert_called_once_with({
        "message": "C2Pro authentication failure",
        "level": "warning",
        "tags": {"c2pro.event": "auth_failure"},
    })


def test_record_auth_failure_is_noop_when_dsn_is_not_set(monkeypatch):
    """
    Verify that record_auth_failure does nothing when the SENTRY_DSN is not set.
    """
    # Mock settings
    mock_settings = MagicMock()
    mock_settings.sentry_dsn = None
    monkeypatch.setattr("src.core.observability.sentry_alerts.settings", mock_settings)

    # Mock sentry_sdk
    mock_capture_event = MagicMock()
    with patch("src.core.observability.sentry_alerts.sentry_sdk.capture_event", mock_capture_event):

        record_auth_failure(
            reason_code="test_reason",
            tenant_id=uuid.uuid4(),
            path="/test/path",
            ip="127.0.0.1"
        )

        mock_capture_event.assert_not_called()


def test_new_scope_sdk_api_is_available_without_network():
    """Exercise the real SDK scope API; mocked calls alone can hide removals."""
    import sentry_sdk

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("observability.scope.compat", "ok")
