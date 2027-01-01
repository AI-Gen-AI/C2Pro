"""Rolling HTTP telemetry behind the pilot's ops alerts.

The alerts are only as good as these numbers, so the window, the percentile
and the identifier normalisation are pinned here.
"""

from __future__ import annotations

from src.core.observability.request_telemetry import (
    RequestTelemetry,
    normalize_method,
    normalize_route,
)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _telemetry() -> tuple[RequestTelemetry, _FakeClock]:
    clock = _FakeClock()
    return RequestTelemetry(window_seconds=900, clock=clock), clock


def test_normalize_route_replaces_identifiers_and_drops_the_query() -> None:
    assert (
        normalize_route("/api/v1/projects/3f1c8b2e-1a4d-4f2b-9c3e-8a7b6d5e4f3a/documents")
        == "/api/v1/projects/{id}/documents"
    )
    assert normalize_route("/api/v1/projects/42?tab=health") == "/api/v1/projects/{id}"
    assert (
        normalize_route("/api/v1/tenants/0123456789abcdef0123456789abcdef/x")
        == "/api/v1/tenants/{id}/x"
    )


def test_snapshot_reports_volume_error_rate_and_latency() -> None:
    telemetry, _ = _telemetry()
    for _ in range(18):
        telemetry.record(method="get", path="/api/v1/projects", status_code=200, duration_ms=120)
    for _ in range(2):
        telemetry.record(method="post", path="/api/v1/documents", status_code=500, duration_ms=900)

    snapshot = telemetry.snapshot()

    assert snapshot.requests == 20
    assert snapshot.errors_5xx == 2
    assert snapshot.error_rate_5xx_pct == 10.0
    # Percentiles report the histogram slot's upper bound, never an understatement.
    assert snapshot.latency_p50_ms == 200.0
    assert snapshot.latency_max_ms == 900.0
    assert [route["route"] for route in snapshot.error_routes] == ["POST /api/v1/documents"]


def test_client_errors_are_not_counted_as_failures() -> None:
    telemetry, _ = _telemetry()
    for status_code in (400, 401, 404, 422):
        telemetry.record(
            method="GET", path="/api/v1/projects", status_code=status_code, duration_ms=30
        )

    snapshot = telemetry.snapshot()

    assert snapshot.requests == 4
    assert snapshot.errors_5xx == 0
    assert snapshot.error_routes == ()


def test_probe_paths_are_not_counted() -> None:
    telemetry, _ = _telemetry()
    telemetry.record(method="GET", path="/health/live", status_code=200, duration_ms=5)
    telemetry.record(method="GET", path="/api/v1/health/ready", status_code=200, duration_ms=5)

    assert telemetry.snapshot().requests == 0


def test_the_window_drops_minutes_older_than_its_length() -> None:
    telemetry, clock = _telemetry()
    telemetry.record(method="GET", path="/api/v1/projects", status_code=200, duration_ms=100)

    clock.advance(16 * 60)

    assert telemetry.snapshot().requests == 0

    telemetry.record(method="GET", path="/api/v1/projects", status_code=200, duration_ms=100)

    assert telemetry.snapshot().requests == 1


def test_requests_slower_than_the_last_slot_report_the_observed_maximum() -> None:
    telemetry, _ = _telemetry()
    for _ in range(4):
        telemetry.record(method="GET", path="/api/v1/analysis", status_code=200, duration_ms=45_000)

    snapshot = telemetry.snapshot()

    assert snapshot.latency_p95_ms == 45_000.0
    assert snapshot.latency_max_ms == 45_000.0


def test_many_distinct_routes_stay_bounded_and_still_count() -> None:
    telemetry, _ = _telemetry()
    for index in range(200):
        telemetry.record(
            method="GET",
            path=f"/api/v1/things/{index}/detail",
            status_code=200,
            duration_ms=80,
        )

    snapshot = telemetry.snapshot()

    assert snapshot.requests == 200
    assert len(snapshot.slowest_routes) <= 5


def test_reset_empties_the_window() -> None:
    telemetry, _ = _telemetry()
    telemetry.record(method="GET", path="/api/v1/projects", status_code=200, duration_ms=100)

    telemetry.reset()

    assert telemetry.snapshot().requests == 0


def test_only_standard_methods_survive_the_label() -> None:
    assert normalize_method("get") == "GET"
    assert normalize_method("PATCH") == "PATCH"
    assert normalize_method("PURGE") == "OTHER"
    assert normalize_method("persona@example.com") == "OTHER"
    assert normalize_method("") == "OTHER"


def test_a_method_the_client_invented_never_reaches_the_published_label() -> None:
    telemetry, _ = _telemetry()
    for _ in range(3):
        telemetry.record(
            method="persona@example.com",
            path="/api/v1/projects/{project_id}",
            status_code=500,
            duration_ms=90,
        )

    snapshot = telemetry.snapshot()

    routes = [route["route"] for route in snapshot.error_routes]
    assert routes == ["OTHER /api/v1/projects/{project_id}"]
    assert "persona@example.com" not in routes[0]
