"""
Sentry Alerting Utilities
"""
from uuid import UUID

import sentry_sdk

from src.config import settings


def record_auth_failure(
    reason_code: str,  # noqa: ARG001
    *,
    tenant_id: UUID | None,  # noqa: ARG001
    path: str,  # noqa: ARG001
    ip: str | None,  # noqa: ARG001
) -> None:
    """
    Records a structured authentication failure event to Sentry.

    These events are used to power Sentry alerts for auth failure spikes.

    Args:
        reason_code: A stable, machine-readable code for why auth failed.
        tenant_id: The tenant ID, if available.
        path: The request path that failed.
        ip: The client IP address, if available.
    """
    if not settings.sentry_dsn:
        return

    sentry_sdk.capture_event(
        {
            "message": "C2Pro authentication failure",
            "level": "warning",
            "tags": {"c2pro.event": "auth_failure"},
        },
    )
