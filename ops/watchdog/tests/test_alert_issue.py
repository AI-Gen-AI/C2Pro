"""How the watchdog's report becomes (and stops being) a GitHub issue."""

from __future__ import annotations

import alert_issue as issue


def _report(**overrides: object) -> dict[str, object]:
    report: dict[str, object] = {
        "service": "piloto",
        "api_url": "https://pilot.test",
        "generated_at": "2027-01-01T09:45:00+00:00",
        "healthy": False,
        "signature": "abc123def456",
        "alerts": [
            {
                "key": "api_5xx_rate",
                "severity": "critical",
                "title": "Errores 5xx por encima del umbral",
                "detail": "12.0% de 200 peticiones en 15 min (umbral 5%)",
            }
        ],
        "probes": [],
        "telemetry": {
            "available": True,
            "reason": None,
            "window_seconds": 900,
            "requests": 200,
            "errors_5xx": 24,
            "error_rate_5xx_pct": 12.0,
            "latency_p95_ms": 800.0,
            "slowest_routes": [],
            "error_routes": [],
        },
    }
    report.update(overrides)
    return report


def test_extract_signature_reads_the_last_marker() -> None:
    first = "<!-- c2pro-ops-alert:signature=111111111111 -->"
    second = "<!-- c2pro-ops-alert:signature=222222222222 -->"

    assert issue.extract_signature(first, second) == "222222222222"
    assert issue.extract_signature("sin marcador") is None


def test_the_issue_body_carries_the_marker_alerts_and_numbers() -> None:
    body = issue.build_issue_body(_report(), "texto del sondeo")

    assert "<!-- c2pro-ops-alert:signature=abc123def456 -->" in body
    assert "Errores 5xx por encima del umbral" in body
    assert "12.0% de 200 peticiones" in body
    assert "200 peticiones" in body
    assert issue.RUNBOOK in body
    assert "texto del sondeo" in body


def test_the_recovery_comment_says_the_pilot_is_back() -> None:
    comment = issue.build_recovery_comment(
        _report(healthy=True, alerts=[], signature="000000000000"), "texto"
    )

    assert "Recuperado" in comment
    assert "signature=000000000000" in comment
