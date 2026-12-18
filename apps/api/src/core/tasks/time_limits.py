"""Soft-time-limit handling shared by the document tasks.

``SoftTimeLimitExceeded`` is an ordinary ``Exception`` raised asynchronously
(a signal in the prefork pool), so it can surface either inside the task's
coroutine or in the event loop around it. Both paths funnel into
``ProcessingTimeLimitExceeded`` so the document ends in a user-visible,
retryable state instead of being abandoned in PARSING.
"""

from __future__ import annotations

try:  # The unit-test bootstrap replaces ``celery`` with a stub that has no submodules.
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - exercised only under the celery stub

    class SoftTimeLimitExceeded(Exception):  # type: ignore[no-redef]
        """Stand-in so imports work without Celery installed."""


__all__ = [
    "PROCESSING_TIME_LIMIT_CODE",
    "PROCESSING_TIME_LIMIT_MESSAGE_ES",
    "TIME_LIMIT_ERRORS",
    "ProcessingTimeLimitExceeded",
    "SoftTimeLimitExceeded",
    "is_time_limit_error",
]

PROCESSING_TIME_LIMIT_MESSAGE_ES = (
    "El procesamiento superó el tiempo máximo; puedes reintentarlo."
)
PROCESSING_TIME_LIMIT_CODE = "PROCESSING_TIME_LIMIT"


class ProcessingTimeLimitExceeded(Exception):  # noqa: N818 - mirrors celery's name
    """The task ran past its soft time limit. Never auto-retried.

    Retrying a task that already burned its whole budget would multiply the
    cost (an N4 analysis bills per run) and keep a worker slot busy for hours.
    The user decides whether to retry.
    """

    def __init__(self, message: str = PROCESSING_TIME_LIMIT_MESSAGE_ES) -> None:
        super().__init__(message)


#: Exceptions that mean "stop, record a visible failure, do not auto-retry".
TIME_LIMIT_ERRORS: tuple[type[BaseException], ...] = (
    SoftTimeLimitExceeded,
    ProcessingTimeLimitExceeded,
)


def is_time_limit_error(error: BaseException) -> bool:
    return isinstance(error, TIME_LIMIT_ERRORS)
