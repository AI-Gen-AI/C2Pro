#!/usr/bin/env python3
"""C2Pro pilot watchdog: turn health probes into an alert somebody receives.

What it answers, every fifteen minutes, without a new paid service:

* does the pilot API answer at all (liveness), is it ready (database, Redis) and
  does a worker consume the queues?
* is the scheduler still ticking (beat heartbeat, which no other probe sees)?
* is the API failing or slow *for real traffic*? That number lives inside the
  API, in the rolling window behind ``GET /api/v1/health/telemetry``, so the
  watchdog reads it there with the ops token.
* is any of that slow enough to be a symptom on its own (probe latency)?

It writes a JSON report and a Spanish text report, posts the same JSON to a
webhook when one is configured, and exits non-zero when there is at least one
alert so the CI run itself is a signal. ``alert_issue.py`` turns the report into
a single GitHub issue (the notification channel that always exists: the repo
already notifies its watchers by mail), which is closed when the pilot recovers.

Nothing here needs credentials except the ops token, and the report carries only
aggregates and endpoint states: no tenant, no user, no document, no body.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

USER_AGENT: Final[str] = "c2pro-ops-watchdog/1.0"
# Probes that must answer 200 and say "healthy" (or "ok" for liveness).
PROBES: Final[tuple[tuple[str, str], ...]] = (
    ("live", "/api/v1/health/live"),
    ("ready", "/api/v1/health/ready"),
    ("worker", "/api/v1/health/worker"),
    ("scheduler", "/api/v1/health/scheduler"),
)
TELEMETRY_PATH: Final[str] = "/api/v1/health/telemetry"
MAX_BODY_BYTES: Final[int] = 65536


@dataclass(frozen=True)
class Thresholds:
    """When a measurement becomes an alert.

    The defaults are the pilot's: 5 % of 5xx over at least 20 requests, a p95
    over 3 s, a probe slower than 5 s, and a scheduler silent for five minutes
    (beat stamps every minute).
    """

    timeout_seconds: float = 15.0
    attempts: int = 2
    retry_delay_seconds: float = 5.0
    probe_latency_ms: float = 5000.0
    error_rate_5xx_pct: float = 5.0
    latency_p95_ms: float = 3000.0
    min_requests: int = 20


@dataclass(frozen=True)
class Probe:
    name: str
    url: str
    ok: bool
    status: int | None
    latency_ms: float
    body: dict[str, Any] | None
    error: str | None
    attempts: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "ok": self.ok,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "attempts": self.attempts,
            "state": _probe_state(self.body),
        }


@dataclass(frozen=True)
class Telemetry:
    available: bool
    reason: str | None
    requests: int = 0
    errors_5xx: int = 0
    error_rate_5xx_pct: float = 0.0
    latency_p95_ms: float = 0.0
    window_seconds: int = 0
    slowest_routes: tuple[dict[str, Any], ...] = ()
    error_routes: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "reason": self.reason,
            "window_seconds": self.window_seconds,
            "requests": self.requests,
            "errors_5xx": self.errors_5xx,
            "error_rate_5xx_pct": self.error_rate_5xx_pct,
            "latency_p95_ms": self.latency_p95_ms,
            "slowest_routes": list(self.slowest_routes),
            "error_routes": list(self.error_routes),
        }


@dataclass(frozen=True)
class Alert:
    key: str
    severity: str
    title: str
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
        }


def _probe_state(body: Mapping[str, Any] | None) -> str | None:
    if body is None:
        return None
    for key in ("status", "detail"):
        value = body.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, Mapping):
            nested = value.get("status")
            if isinstance(nested, str):
                return nested
    return None


def _decode(raw: bytes) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _http_get(url: str, timeout: float, headers: Mapping[str, str]) -> tuple[int, bytes]:
    """GET that returns the status and body for 4xx/5xx instead of raising."""

    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(MAX_BODY_BYTES)


def _failure_detail(status: int | None, body: Mapping[str, Any] | None) -> str:
    """A short, non-sensitive reason taken from the probe's own payload."""

    if body is not None:
        detail = body.get("detail")
        if isinstance(detail, Mapping):
            parts = [
                f"{key}={detail[key]}"
                for key in ("status", "reason", "database", "redis", "error")
                if key in detail
            ]
            if parts:
                return f"HTTP {status}: " + ", ".join(str(part) for part in parts)
        if isinstance(detail, str) and detail:
            return f"HTTP {status}: {detail}"
        state = body.get("status")
        if isinstance(state, str):
            return f"HTTP {status}: status={state}"
    return f"HTTP {status}" if status is not None else "sin respuesta"


def probe(
    name: str,
    path: str,
    base_url: str,
    *,
    thresholds: Thresholds,
    headers: Mapping[str, str] | None = None,
    fetch: Callable[[str, float, Mapping[str, str]], tuple[int, bytes]] = _http_get,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.perf_counter,
) -> Probe:
    """Probe one endpoint, retrying the transient case before calling it down."""

    url = base_url.rstrip("/") + path
    attempts = max(thresholds.attempts, 1)
    status: int | None = None
    body: dict[str, Any] | None = None
    error: str | None = None
    used = 0

    for attempt in range(1, attempts + 1):
        used = attempt
        started = clock()
        try:
            status, raw = fetch(url, thresholds.timeout_seconds, headers or {})
        except Exception as exc:  # any transport error is a failed probe
            status, body = None, None
            error = f"{type(exc).__name__}: {exc}"[:200]
        else:
            latency_ms = round((clock() - started) * 1000, 1)
            body = _decode(raw)
            if status == 200:
                return Probe(
                    name=name,
                    url=url,
                    ok=True,
                    status=status,
                    latency_ms=latency_ms,
                    body=body,
                    error=None,
                    attempts=attempt,
                )
            error = _failure_detail(status, body)
        if attempt < attempts:
            sleep(thresholds.retry_delay_seconds)

    return Probe(
        name=name,
        url=url,
        ok=False,
        status=status,
        latency_ms=0.0,
        body=body,
        error=error,
        attempts=used,
    )


def read_telemetry(
    base_url: str,
    token: str | None,
    *,
    thresholds: Thresholds,
    fetch: Callable[[str, float, Mapping[str, str]], tuple[int, bytes]] = _http_get,
) -> Telemetry:
    """Read the API's rolling window, or say precisely why it is not available."""

    if not token:
        return Telemetry(available=False, reason="ops_token_not_configured")
    url = base_url.rstrip("/") + TELEMETRY_PATH
    try:
        status, raw = fetch(url, thresholds.timeout_seconds, {"X-Ops-Token": token})
    except Exception as exc:  # a broken read is a missing measurement
        return Telemetry(available=False, reason=f"{type(exc).__name__}: {exc}"[:160])
    if status != 200:
        return Telemetry(available=False, reason=f"http_{status}")
    body = _decode(raw)
    if body is None:
        return Telemetry(available=False, reason="invalid_json")

    latency = body.get("latency_ms")
    latency_p95 = latency.get("p95") if isinstance(latency, Mapping) else None
    return Telemetry(
        available=True,
        reason=None,
        requests=_as_int(body.get("requests")),
        errors_5xx=_as_int(body.get("errors_5xx")),
        error_rate_5xx_pct=_as_float(body.get("error_rate_5xx_pct")),
        latency_p95_ms=_as_float(latency_p95),
        window_seconds=_as_int(body.get("window_seconds")),
        slowest_routes=_as_routes(body.get("slowest_routes")),
        error_routes=_as_routes(body.get("error_routes")),
    )


def _as_int(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _as_float(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _as_routes(value: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    routes: list[dict[str, Any]] = []
    for item in value[:5]:
        if isinstance(item, Mapping):
            routes.append(
                {
                    "route": str(item.get("route", ""))[:80],
                    "requests": _as_int(item.get("requests")),
                    "errors_5xx": _as_int(item.get("errors_5xx")),
                    "p95_ms": _as_float(item.get("p95_ms")),
                }
            )
    return tuple(routes)


def evaluate(
    probes: Mapping[str, Probe], telemetry: Telemetry, thresholds: Thresholds
) -> list[Alert]:
    """Turn the measurements into alerts. Pure: every rule is visible here."""

    return [*_probe_alerts(probes, thresholds), *_traffic_alerts(telemetry, thresholds)]


_PROBE_RULES: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("live", "api_liveness", "critical", "La API del piloto no responde"),
    ("ready", "api_readiness", "critical", "La API del piloto no está lista"),
    ("worker", "worker_unavailable", "critical", "El worker no está consumiendo las colas"),
    ("scheduler", "scheduler_heartbeat", "warning", "El planificador (scheduler) no late"),
)
_SCHEDULER_NOTE: Final[str] = (
    " · si el servicio acaba de arrancar, espera cinco minutos antes de escalar"
)


def _probe_alerts(probes: Mapping[str, Probe], thresholds: Thresholds) -> list[Alert]:
    """One alert per endpoint that does not answer, plus the slow ones."""

    alerts: list[Alert] = []
    for name, key, severity, title in _PROBE_RULES:
        result = probes.get(name)
        if result is None or result.ok:
            continue
        note = _SCHEDULER_NOTE if name == "scheduler" else ""
        alerts.append(
            Alert(
                key=key,
                severity=severity,
                title=title,
                detail=f"{result.url} · {result.error} · {result.attempts} intento(s){note}",
            )
        )

    for name in ("live", "ready"):
        result = probes.get(name)
        if result is None or not result.ok:
            continue
        if result.latency_ms >= thresholds.probe_latency_ms:
            alerts.append(
                Alert(
                    key=f"probe_latency_{name}",
                    severity="warning",
                    title=f"La API responde lenta en {name}",
                    detail=(
                        f"{result.url} · {result.latency_ms} ms "
                        f"(umbral {thresholds.probe_latency_ms:.0f} ms)"
                    ),
                )
            )
    return alerts


def _traffic_alerts(telemetry: Telemetry, thresholds: Thresholds) -> list[Alert]:
    """What the API's own rolling window says about real traffic."""

    if not telemetry.available:
        if telemetry.reason == "ops_token_not_configured":
            return []
        return [
            Alert(
                key="telemetry_unavailable",
                severity="warning",
                title="No hay telemetría de tráfico del piloto",
                detail=(
                    f"{TELEMETRY_PATH} · {telemetry.reason} · sin este dato no se puede "
                    "vigilar el 5xx ni la latencia real"
                ),
            )
        ]

    if telemetry.requests < thresholds.min_requests:
        return []

    alerts: list[Alert] = []
    if telemetry.error_rate_5xx_pct >= thresholds.error_rate_5xx_pct:
        worst = ", ".join(
            f"{route['route']} ({route['errors_5xx']}/{route['requests']})"
            for route in telemetry.error_routes[:3]
        )
        alerts.append(
            Alert(
                key="api_5xx_rate",
                severity="critical",
                title="Errores 5xx por encima del umbral",
                detail=(
                    f"{telemetry.error_rate_5xx_pct:.1f}% de {telemetry.requests} "
                    f"peticiones en {telemetry.window_seconds // 60} min "
                    f"(umbral {thresholds.error_rate_5xx_pct:.0f}%)"
                    + (f" · {worst}" if worst else "")
                ),
            )
        )
    if telemetry.latency_p95_ms >= thresholds.latency_p95_ms:
        slowest = ", ".join(
            f"{route['route']} p95 {route['p95_ms']:.0f} ms"
            for route in telemetry.slowest_routes[:3]
        )
        alerts.append(
            Alert(
                key="api_latency_p95",
                severity="warning",
                title="Latencia p95 por encima del umbral",
                detail=(
                    f"p95 {telemetry.latency_p95_ms:.0f} ms sobre "
                    f"{telemetry.requests} peticiones "
                    f"(umbral {thresholds.latency_p95_ms:.0f} ms)"
                    + (f" · {slowest}" if slowest else "")
                ),
            )
        )
    return alerts


def signature(alerts: Sequence[Alert]) -> str:
    """Stable fingerprint of the alert set, so one incident is not re-commented."""

    material = "|".join(sorted(f"{alert.severity}:{alert.key}" for alert in alerts))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def render_text(report: Mapping[str, Any]) -> str:
    """The message a person reads: what is wrong, with the numbers behind it."""

    alerts = report.get("alerts") or []
    lines = [
        f"C2Pro · alertas del {report.get('service', 'piloto')} · {report.get('generated_at', '')}",
        "",
    ]
    if not alerts:
        lines.append("Sin alertas: el piloto responde y está dentro de umbrales.")
    for alert in alerts:
        severity = "CRÍTICO" if alert.get("severity") == "critical" else "AVISO"
        lines.append(f"{severity} · {alert.get('title')}")
        lines.append(f"  {alert.get('detail')}")
        lines.append("")

    telemetry = report.get("telemetry") or {}
    if telemetry.get("available"):
        lines.append(
            "Tráfico: "
            f"{telemetry.get('requests')} peticiones en "
            f"{int(telemetry.get('window_seconds') or 0) // 60} min · "
            f"5xx {telemetry.get('error_rate_5xx_pct')}% · "
            f"p95 {telemetry.get('latency_p95_ms')} ms"
        )
    else:
        lines.append(f"Tráfico: sin dato ({telemetry.get('reason')})")
    lines.extend(
        f"  {probe_result.get('name')}: "
        f"{'OK' if probe_result.get('ok') else 'FALLO'} · "
        f"{probe_result.get('latency_ms')} ms · "
        f"{probe_result.get('state') or probe_result.get('error') or ''}"
        for probe_result in report.get("probes") or []
    )
    return "\n".join(lines).rstrip() + "\n"


def build_report(
    service: str,
    api_url: str,
    probes: Sequence[Probe],
    telemetry: Telemetry,
    alerts: Sequence[Alert],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or datetime.now(UTC)
    return {
        "service": service,
        "api_url": api_url,
        "generated_at": moment.isoformat(),
        "healthy": not alerts,
        "signature": signature(alerts),
        "alerts": [alert.as_dict() for alert in alerts],
        "probes": [probe_result.as_dict() for probe_result in probes],
        "telemetry": telemetry.as_dict(),
    }


def safe_webhook_url(url: str) -> str | None:
    """Accept only an https webhook to a public host, never a local or private one."""

    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        return None
    host = parts.hostname.lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            return None
        return url.strip()
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
    ):
        return None
    return url.strip()


def post_webhook(url: str, report: Mapping[str, Any], text: str) -> str:
    """Post the report as one JSON line. ``text`` is what Slack-style hooks show."""

    payload = json.dumps({**report, "text": text}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return f"webhook {response.status}"
    except Exception as exc:  # a failed webhook must not hide the alert
        return f"webhook error: {type(exc).__name__}: {exc}"[:160]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="C2Pro pilot watchdog")
    parser.add_argument("--api-url", default=os.getenv("C2PRO_API_URL", ""))
    parser.add_argument("--service", default="piloto")
    parser.add_argument(
        "--no-fail",
        action="store_true",
        help="exit 0 even with alerts (the report still says so)",
    )
    args = parser.parse_args(argv)

    api_url = str(args.api_url or "").strip()
    if not api_url:
        print(
            "C2PRO_API_URL is empty: set the pilot API base URL (repository variable "
            "PILOT_API_URL) before the watchdog can probe anything.",
            file=sys.stderr,
        )
        return 2

    thresholds = Thresholds()
    probes = [probe(name, path, api_url, thresholds=thresholds) for name, path in PROBES]
    telemetry = read_telemetry(
        api_url, os.getenv("C2PRO_OPS_TOKEN", "").strip() or None, thresholds=thresholds
    )
    alerts = evaluate({result.name: result for result in probes}, telemetry, thresholds)
    report = build_report(args.service, api_url, probes, telemetry, alerts)
    text = render_text(report)

    # The paths are fixed and live in the report directory the runner sets, so no
    # path ever comes from the command line.
    report_dir = os.getenv("C2PRO_REPORT_DIR", "").strip() or tempfile.gettempdir()
    os.makedirs(report_dir, exist_ok=True)
    with open(os.path.join(report_dir, "alertas.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(report_dir, "alertas.txt"), "w", encoding="utf-8") as handle:
        handle.write(text)

    print(text)
    webhook_url = os.getenv("C2PRO_ALERT_WEBHOOK_URL", "").strip()
    if webhook_url:
        safe = safe_webhook_url(webhook_url)
        if safe is None:
            print("webhook ignorado: solo se acepta https a un host público")
        else:
            print(post_webhook(safe, report, text))

    if alerts and not args.no_fail:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
