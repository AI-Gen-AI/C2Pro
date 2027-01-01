"""Rolling HTTP telemetry for the pilot's operational alerts.

The pilot had no signal when the API answered 5xx or got slow: the first person
to notice was whoever was using the product. This module keeps a bounded,
in-process window of what the API is serving, so an outside watchdog can ask one
question (``GET /api/v1/health/telemetry``) and decide whether to alert. It needs
no new monitoring service and stores no per-request record.

What it keeps, per minute: how many requests were served, how many of them ended
in 5xx, a latency histogram and per-route counters. It never keeps the body, the
query string, the user, the tenant or any identifier: route labels are normalised
and identifiers become ``{id}``.

It is deliberately cheap and self-contained (a lock and a few integers per
minute, standard library only) and every failure is swallowed, so telemetry can
never break a request.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

# Upper bounds of the latency histogram, in milliseconds. The last slot is the
# overflow (anything slower than the last bound).
LATENCY_BUCKETS_MS: Final[tuple[int, ...]] = (
    50,
    100,
    200,
    300,
    500,
    750,
    1000,
    1500,
    2000,
    3000,
    5000,
    10000,
    30000,
)

DEFAULT_WINDOW_SECONDS: Final[int] = 900
MAX_TRACKED_ROUTES: Final[int] = 40
MAX_ROUTE_LABEL_CHARS: Final[int] = 80
# Probes must not pollute the numbers the probes themselves are watching.
_SKIPPED_PREFIXES: Final[tuple[str, ...]] = ("/health", "/api/v1/health")

# Closed list of methods the label may carry. The method is a token the client
# chooses, so anything outside this set is published as ``OTHER``: the report is
# public and no client-written text may reach it.
STANDARD_METHODS: Final[frozenset[str]] = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}
)
OTHER_METHOD_LABEL: Final[str] = "OTHER"

_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_HEX_ID_RE: Final[re.Pattern[str]] = re.compile(r"(?<=/)[0-9a-fA-F]{16,}(?=/|$)")
_NUMBER_ID_RE: Final[re.Pattern[str]] = re.compile(r"(?<=/)\d+(?=/|$)")


def normalize_method(method: str) -> str:
    """The request method reduced to the closed list, or ``OTHER``.

    A client can send any token as its method; only a standard one is published.
    """

    candidate = (method or "").strip().upper()
    return candidate if candidate in STANDARD_METHODS else OTHER_METHOD_LABEL


def normalize_route(path: str) -> str:
    """Return a bounded, identifier-free label for a request path.

    ``/api/v1/projects/3f1c.../documents/42`` becomes
    ``/api/v1/projects/{id}/documents/{id}``, which keeps the cardinality of the
    counters bounded and keeps identifiers out of the report.
    """

    clean = path.split("?", 1)[0] or "/"
    clean = _UUID_RE.sub("{id}", clean)
    clean = _HEX_ID_RE.sub("{id}", clean)
    clean = _NUMBER_ID_RE.sub("{id}", clean)
    return clean[:MAX_ROUTE_LABEL_CHARS]


def _is_probe(path: str) -> bool:
    return path.startswith(_SKIPPED_PREFIXES)


def _empty_histogram() -> list[int]:
    return [0] * (len(LATENCY_BUCKETS_MS) + 1)


def _bucket_index(duration_ms: float) -> int:
    for index, bound in enumerate(LATENCY_BUCKETS_MS):
        if duration_ms <= bound:
            return index
    return len(LATENCY_BUCKETS_MS)


def _percentile(counts: list[int], max_ms: float, percentile: float, total: int) -> float:
    """Upper bound of the histogram slot that holds ``percentile`` of the samples.

    The value reported is the slot's upper bound, so it never understates the
    real latency; for the overflow slot the observed maximum is exact.
    """

    if total <= 0:
        return 0.0
    target = percentile * total
    cumulative = 0
    for index, count in enumerate(counts):
        cumulative += count
        if cumulative >= target:
            if index < len(LATENCY_BUCKETS_MS):
                return float(LATENCY_BUCKETS_MS[index])
            return round(max_ms, 1)
    return round(max_ms, 1)


@dataclass
class _RouteCounters:
    requests: int = 0
    errors_5xx: int = 0
    latency: list[int] = field(default_factory=_empty_histogram)
    max_ms: float = 0.0


@dataclass
class _MinuteBucket:
    requests: int = 0
    errors_5xx: int = 0
    latency: list[int] = field(default_factory=_empty_histogram)
    max_ms: float = 0.0
    routes: dict[str, _RouteCounters] = field(default_factory=dict)


@dataclass(frozen=True)
class _RouteReport:
    route: str
    requests: int
    errors_5xx: int
    p95_ms: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "route": self.route,
            "requests": self.requests,
            "errors_5xx": self.errors_5xx,
            "p95_ms": self.p95_ms,
        }


@dataclass(frozen=True)
class TelemetrySnapshot:
    """What the API served inside the rolling window."""

    window_seconds: int
    requests: int
    errors_5xx: int
    error_rate_5xx_pct: float
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    latency_max_ms: float
    slowest_routes: tuple[dict[str, Any], ...]
    error_routes: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "window_seconds": self.window_seconds,
            "requests": self.requests,
            "errors_5xx": self.errors_5xx,
            "error_rate_5xx_pct": self.error_rate_5xx_pct,
            "latency_ms": {
                "p50": self.latency_p50_ms,
                "p95": self.latency_p95_ms,
                "p99": self.latency_p99_ms,
                "max": self.latency_max_ms,
            },
            "slowest_routes": list(self.slowest_routes),
            "error_routes": list(self.error_routes),
        }


class RequestTelemetry:
    """Bounded rolling window of HTTP request outcomes."""

    def __init__(
        self,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_routes: int = MAX_TRACKED_ROUTES,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self._window_seconds = window_seconds
        self._clock = clock
        self._max_routes = max_routes
        self._lock = threading.Lock()
        self._buckets: dict[int, _MinuteBucket] = {}

    @property
    def window_seconds(self) -> int:
        return self._window_seconds

    def reset(self) -> None:
        """Drop everything recorded so far (tests and a controlled restart)."""

        with self._lock:
            self._buckets.clear()

    def record(self, *, method: str, path: str, status_code: int, duration_ms: float) -> None:
        """Record one served request. Cheap: no I/O, no allocation per call."""

        if _is_probe(path):
            return
        label = f"{normalize_method(method)} {normalize_route(path)}"[:MAX_ROUTE_LABEL_CHARS]
        duration = max(float(duration_ms), 0.0)
        slot = _bucket_index(duration)
        failed = 500 <= status_code < 600
        minute = self._minute_index(self._clock())

        with self._lock:
            self._prune(minute)
            bucket = self._buckets.get(minute)
            if bucket is None:
                bucket = _MinuteBucket()
                self._buckets[minute] = bucket
            bucket.requests += 1
            bucket.latency[slot] += 1
            bucket.max_ms = max(bucket.max_ms, duration)
            if failed:
                bucket.errors_5xx += 1

            counters = bucket.routes.get(label)
            if counters is None and len(bucket.routes) < self._max_routes:
                counters = _RouteCounters()
                bucket.routes[label] = counters
            if counters is not None:
                counters.requests += 1
                counters.latency[slot] += 1
                counters.max_ms = max(counters.max_ms, duration)
                if failed:
                    counters.errors_5xx += 1

    def snapshot(self) -> TelemetrySnapshot:
        """Aggregate the window into the numbers the alerts are written against."""

        minute = self._minute_index(self._clock())
        with self._lock:
            self._prune(minute)
            buckets = list(self._buckets.values())

        requests = sum(bucket.requests for bucket in buckets)
        errors = sum(bucket.errors_5xx for bucket in buckets)
        histogram = _empty_histogram()
        max_ms = 0.0
        routes: dict[str, _RouteCounters] = {}
        for bucket in buckets:
            for index, count in enumerate(bucket.latency):
                histogram[index] += count
            max_ms = max(max_ms, bucket.max_ms)
            for label, counters in bucket.routes.items():
                merged = routes.get(label)
                if merged is None:
                    merged = _RouteCounters()
                    routes[label] = merged
                merged.requests += counters.requests
                merged.errors_5xx += counters.errors_5xx
                merged.max_ms = max(merged.max_ms, counters.max_ms)
                for index, count in enumerate(counters.latency):
                    merged.latency[index] += count

        error_rate = (errors / requests * 100.0) if requests else 0.0
        reports = [
            _RouteReport(
                route=label,
                requests=counters.requests,
                errors_5xx=counters.errors_5xx,
                p95_ms=_percentile(counters.latency, counters.max_ms, 0.95, counters.requests),
            )
            for label, counters in routes.items()
        ]
        slowest = [report for report in reports if report.requests >= 3]
        slowest.sort(key=lambda report: (-report.p95_ms, -report.requests))
        failing = [report for report in reports if report.errors_5xx > 0]
        failing.sort(key=lambda report: (-report.errors_5xx, -report.requests))

        return TelemetrySnapshot(
            window_seconds=self._window_seconds,
            requests=requests,
            errors_5xx=errors,
            error_rate_5xx_pct=round(error_rate, 2),
            latency_p50_ms=_percentile(histogram, max_ms, 0.50, requests),
            latency_p95_ms=_percentile(histogram, max_ms, 0.95, requests),
            latency_p99_ms=_percentile(histogram, max_ms, 0.99, requests),
            latency_max_ms=round(max_ms, 1),
            slowest_routes=tuple(report.as_dict() for report in slowest[:5]),
            error_routes=tuple(report.as_dict() for report in failing[:5]),
        )

    def _minute_index(self, now: float) -> int:
        return int(now // 60)

    def _prune(self, current_minute: int) -> None:
        oldest = current_minute - self._window_seconds // 60
        stale = [index for index in self._buckets if index < oldest]
        for index in stale:
            del self._buckets[index]


_HTTP_TELEMETRY: Final[RequestTelemetry] = RequestTelemetry()


def get_http_telemetry() -> RequestTelemetry:
    """The process-wide window the middleware writes to and the probe reads."""

    return _HTTP_TELEMETRY


def record_http_request(*, method: str, path: str, status_code: int, duration_ms: float) -> None:
    """Record a request, swallowing every error: telemetry never breaks a request."""

    try:
        _HTTP_TELEMETRY.record(
            method=method, path=path, status_code=status_code, duration_ms=duration_ms
        )
    except Exception:  # observability must never fail the request
        return
