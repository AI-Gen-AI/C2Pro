"""The pilot watchdog: probes, thresholds and the message a person receives.

Every rule is a pure function so the alerting behaviour can be pinned without
network, without Railway and without a pilot.
"""

from __future__ import annotations

import json
import urllib.error
from collections.abc import Mapping

import c2pro_watchdog as watchdog
import pytest


class _Clock:
    def __init__(self, step_ms: float = 100.0) -> None:
        self.now = 0.0
        self.step_ms = step_ms

    def __call__(self) -> float:
        self.now += self.step_ms / 1000.0
        return self.now


class _Router:
    """Fake HTTP layer: path suffix -> (status, payload) or an exception."""

    def __init__(self, routes: Mapping[str, object]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def __call__(self, url: str, _timeout: float, _headers: Mapping[str, str]) -> tuple[int, bytes]:
        self.calls.append(url)
        for suffix, answer in self.routes.items():
            if url.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                status, payload = answer  # type: ignore[misc]
                return status, json.dumps(payload).encode("utf-8")
        raise AssertionError(f"unexpected url {url}")


def _healthy_probes() -> dict[str, watchdog.Probe]:
    return {
        name: watchdog.Probe(
            name=name,
            url=f"https://pilot.test{path}",
            ok=True,
            status=200,
            latency_ms=120.0,
            body={"status": "ok"},
            error=None,
            attempts=1,
        )
        for name, path in watchdog.PROBES
    }


def _healthy_telemetry(**overrides: object) -> watchdog.Telemetry:
    values: dict[str, object] = {
        "available": True,
        "reason": None,
        "requests": 120,
        "errors_5xx": 0,
        "error_rate_5xx_pct": 0.0,
        "latency_p95_ms": 400.0,
        "window_seconds": 900,
        "slowest_routes": (),
        "error_routes": (),
    }
    values.update(overrides)
    return watchdog.Telemetry(**values)  # type: ignore[arg-type]


def test_probe_returns_latency_and_state_when_the_endpoint_answers() -> None:
    router = _Router({"/api/v1/health/live": (200, {"status": "ok"})})

    result = watchdog.probe(
        "live",
        "/api/v1/health/live",
        "https://pilot.test/",
        thresholds=watchdog.Thresholds(),
        fetch=router,
        clock=_Clock(120.0),
    )

    assert result.ok is True
    assert result.latency_ms == pytest.approx(120.0)
    assert result.attempts == 1
    assert result.as_dict()["state"] == "ok"


def test_probe_retries_a_transport_error_before_calling_the_api_down() -> None:
    router = _Router(
        {"/api/v1/health/ready": (503, {"detail": {"status": "unhealthy", "database": "down"}})}
    )
    sleeps: list[float] = []

    result = watchdog.probe(
        "ready",
        "/api/v1/health/ready",
        "https://pilot.test",
        thresholds=watchdog.Thresholds(attempts=2, retry_delay_seconds=5.0),
        fetch=router,
        sleep=sleeps.append,
        clock=_Clock(),
    )

    assert result.ok is False
    assert result.attempts == 2
    assert "database=down" in (result.error or "")
    assert sleeps == [5.0]
    assert len(router.calls) == 2


def test_probe_reports_a_network_error_after_the_last_attempt() -> None:
    router = _Router({"/api/v1/health/live": urllib.error.URLError("timed out")})

    result = watchdog.probe(
        "live",
        "/api/v1/health/live",
        "https://pilot.test",
        thresholds=watchdog.Thresholds(attempts=2, retry_delay_seconds=0.0),
        fetch=router,
        sleep=lambda _: None,
        clock=_Clock(),
    )

    assert result.ok is False
    assert result.status is None
    assert "URLError" in (result.error or "")


def test_a_healthy_pilot_produces_no_alerts() -> None:
    alerts = watchdog.evaluate(_healthy_probes(), _healthy_telemetry(), watchdog.Thresholds())

    assert alerts == []


def test_a_failing_readiness_probe_is_critical() -> None:
    probes = _healthy_probes()
    probes["ready"] = watchdog.Probe(
        name="ready",
        url="https://pilot.test/api/v1/health/ready",
        ok=False,
        status=503,
        latency_ms=0.0,
        body={"detail": {"status": "unhealthy", "database": "down"}},
        error="HTTP 503: status=unhealthy, database=down",
        attempts=2,
    )

    alerts = watchdog.evaluate(probes, _healthy_telemetry(), watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["api_readiness"]
    assert alerts[0].severity == "critical"
    assert "database=down" in alerts[0].detail


def test_a_silent_scheduler_is_a_warning_not_a_page() -> None:
    probes = _healthy_probes()
    probes["scheduler"] = watchdog.Probe(
        name="scheduler",
        url="https://pilot.test/api/v1/health/scheduler",
        ok=False,
        status=503,
        latency_ms=0.0,
        body={"detail": {"status": "missing", "reason": "no_scheduler_heartbeat"}},
        error="HTTP 503: status=missing, reason=no_scheduler_heartbeat",
        attempts=2,
    )

    alerts = watchdog.evaluate(probes, _healthy_telemetry(), watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["scheduler_heartbeat"]
    assert alerts[0].severity == "warning"


def test_the_5xx_rule_needs_enough_traffic_to_be_meaningful() -> None:
    quiet = _healthy_telemetry(requests=3, errors_5xx=3, error_rate_5xx_pct=100.0)
    busy = _healthy_telemetry(requests=200, errors_5xx=20, error_rate_5xx_pct=10.0)

    assert watchdog.evaluate(_healthy_probes(), quiet, watchdog.Thresholds()) == []

    alerts = watchdog.evaluate(_healthy_probes(), busy, watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["api_5xx_rate"]
    assert alerts[0].severity == "critical"


def test_the_latency_rule_fires_above_the_p95_threshold() -> None:
    slow = _healthy_telemetry(
        latency_p95_ms=4200.0,
        slowest_routes=(
            {"route": "GET /api/v1/analysis", "requests": 40, "errors_5xx": 0, "p95_ms": 4200.0},
        ),
    )

    alerts = watchdog.evaluate(_healthy_probes(), slow, watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["api_latency_p95"]
    assert "GET /api/v1/analysis" in alerts[0].detail


def test_missing_telemetry_only_alerts_when_a_token_is_configured() -> None:
    no_token = watchdog.Telemetry(available=False, reason="ops_token_not_configured")
    broken = watchdog.Telemetry(available=False, reason="http_404")

    assert watchdog.evaluate(_healthy_probes(), no_token, watchdog.Thresholds()) == []

    alerts = watchdog.evaluate(_healthy_probes(), broken, watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["telemetry_unavailable"]


def test_a_slow_probe_is_a_warning_of_its_own() -> None:
    probes = _healthy_probes()
    probes["live"] = watchdog.Probe(
        name="live",
        url="https://pilot.test/api/v1/health/live",
        ok=True,
        status=200,
        latency_ms=6000.0,
        body={"status": "ok"},
        error=None,
        attempts=1,
    )

    alerts = watchdog.evaluate(probes, _healthy_telemetry(), watchdog.Thresholds())

    assert [alert.key for alert in alerts] == ["probe_latency_live"]


def test_the_signature_ignores_the_order_of_the_alerts() -> None:
    first = watchdog.Alert(key="api_5xx_rate", severity="critical", title="a", detail="a")
    second = watchdog.Alert(key="api_latency_p95", severity="warning", title="b", detail="b")

    assert watchdog.signature([first, second]) == watchdog.signature([second, first])
    assert watchdog.signature([first]) != watchdog.signature([second])


def test_the_text_report_names_the_alert_and_the_traffic() -> None:
    alert = watchdog.Alert(
        key="api_5xx_rate",
        severity="critical",
        title="Errores 5xx por encima del umbral",
        detail="12.0% de 200 peticiones en 15 min (umbral 5%)",
    )
    report = watchdog.build_report(
        "piloto",
        "https://pilot.test",
        list(_healthy_probes().values()),
        _healthy_telemetry(),
        [alert],
    )

    text = watchdog.render_text(report)

    assert "CRÍTICO · Errores 5xx por encima del umbral" in text
    assert "12.0% de 200 peticiones" in text
    assert "Tráfico: 120 peticiones en 15 min" in text
    assert report["healthy"] is False


def test_the_report_is_json_serialisable_and_keeps_its_signature() -> None:
    report = watchdog.build_report(
        "piloto", "https://pilot.test", list(_healthy_probes().values()), _healthy_telemetry(), []
    )

    assert json.loads(json.dumps(report))["signature"] == report["signature"]
    assert report["healthy"] is True


def test_main_refuses_to_run_without_an_api_url() -> None:
    assert watchdog.main(["--api-url", ""]) == 2


def test_main_exits_non_zero_when_there_are_alerts(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("C2PRO_REPORT_DIR", str(tmp_path))
    monkeypatch.setattr(
        watchdog,
        "probe",
        lambda name, path, base_url, **_: watchdog.Probe(
            name=name,
            url=base_url + path,
            ok=False,
            status=None,
            latency_ms=0.0,
            body=None,
            error="URLError: timed out",
            attempts=2,
        ),
    )
    monkeypatch.setattr(
        watchdog,
        "read_telemetry",
        lambda *_args, **_kwargs: watchdog.Telemetry(available=False, reason="http_404"),
    )

    assert watchdog.main(["--api-url", "https://pilot.test"]) == 1
    assert (tmp_path / "alertas.json").is_file()
    assert (tmp_path / "alertas.txt").is_file()
    assert watchdog.main(["--api-url", "https://pilot.test", "--no-fail"]) == 0


def test_only_a_public_https_webhook_is_accepted() -> None:
    assert watchdog.safe_webhook_url("https://hooks.slack.com/services/T/B/x") is not None
    assert watchdog.safe_webhook_url("http://hooks.slack.com/services/T/B/x") is None
    assert watchdog.safe_webhook_url("https://localhost/hook") is None
    assert watchdog.safe_webhook_url("https://127.0.0.1/hook") is None
    assert watchdog.safe_webhook_url("https://10.0.0.5/hook") is None
    assert watchdog.safe_webhook_url("https://alerts.interno.local/hook") is None
