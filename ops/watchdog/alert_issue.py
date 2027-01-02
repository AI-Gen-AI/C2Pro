#!/usr/bin/env python3
"""Publish the watchdog's report as one GitHub issue, and close it on recovery.

The pilot has no on-call mailbox and no paid paging service, but the repository
already notifies its watchers by mail when an issue opens or a run fails. So the
issue *is* the channel: one open issue means the pilot is out of thresholds, its
body carries the numbers, and a new comment appears only when the alert set
changes (same signature, no noise). When the pilot recovers, the issue is closed
with the recovery note, which is the message that says "ya está".

The report arrives on stdin, never as a path argument: the watchdog wrote it and
the workflow pipes it, so no path from a command line reaches a file open here.

Nothing private goes in here: the report holds endpoint states and aggregates.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any, Final

from c2pro_watchdog import render_text

LABEL: Final[str] = "alerta-ops"
ISSUE_TITLE: Final[str] = "[alerta-ops] El piloto necesita atención"
RUNBOOK: Final[str] = "docs/runbooks/OPS_ALERTS.md"
MARKER_RE: Final[re.Pattern[str]] = re.compile(r"<!-- c2pro-ops-alert:signature=([0-9a-f]{12}) -->")


def extract_signature(*texts: str) -> str | None:
    """Last signature written in an issue body or its comments."""

    found: str | None = None
    for text in texts:
        for match in MARKER_RE.finditer(text or ""):
            found = match.group(1)
    return found


def build_issue_body(report: Mapping[str, Any], text: str) -> str:
    alerts = report.get("alerts") or []
    telemetry = report.get("telemetry") or {}
    lines = [
        f"<!-- c2pro-ops-alert:signature={report.get('signature', '')} -->",
        f"Servicio: **{report.get('service', 'piloto')}** · API: {report.get('api_url', '')}",
        f"Medido: {report.get('generated_at', '')}",
        "",
        f"{len(alerts)} alerta(s):",
        "",
        "| Severidad | Alerta | Detalle |",
        "| --- | --- | --- |",
    ]
    lines.extend(
        "| {severity} | {title} | {detail} |".format(
            severity="CRÍTICO" if alert.get("severity") == "critical" else "AVISO",
            title=alert.get("title", ""),
            detail=str(alert.get("detail", "")).replace("|", "\\|"),
        )
        for alert in alerts
    )
    lines += [
        "",
        f"Tráfico: {telemetry.get('requests', 0)} peticiones · "
        f"5xx {telemetry.get('error_rate_5xx_pct', 0)}% · "
        f"p95 {telemetry.get('latency_p95_ms', 0)} ms",
        "",
        "```",
        text.strip(),
        "```",
        "",
        f"Qué hacer: {RUNBOOK}. Esta incidencia se cierra sola cuando el piloto "
        "vuelve a estar dentro de umbrales.",
    ]
    return "\n".join(lines) + "\n"


def build_recovery_comment(report: Mapping[str, Any], text: str) -> str:
    return (
        "\n".join(
            [
                f"<!-- c2pro-ops-alert:signature={report.get('signature', '')} -->",
                f"Recuperado: {report.get('generated_at', '')}. El piloto vuelve a estar "
                "dentro de umbrales.",
                "",
                "```",
                text.strip(),
                "```",
            ]
        )
        + "\n"
    )


def _gh(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=False)


def _write_temp(content: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as handle:
        handle.write(content)
        return handle.name


def _open_issues() -> list[dict[str, Any]]:
    result = _gh(
        "issue",
        "list",
        "--label",
        LABEL,
        "--state",
        "open",
        "--limit",
        "5",
        "--json",
        "number,body,comments",
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh issue list failed: {result.stderr.strip()[:300]}")
    payload = json.loads(result.stdout or "[]")
    return payload if isinstance(payload, list) else []


def _comment_texts(issue: Mapping[str, Any]) -> list[str]:
    comments = issue.get("comments") or []
    return [str(comment.get("body", "")) for comment in comments if isinstance(comment, Mapping)]


def _ensure_label() -> None:
    _gh(
        "label",
        "create",
        LABEL,
        "--force",
        "--color",
        "B60205",
        "--description",
        "Alerta automática del watchdog del piloto",
    )


def _publish_alerts(
    report: Mapping[str, Any], text: str, issues: Sequence[Mapping[str, Any]]
) -> str:
    body = build_issue_body(report, text)
    if not issues:
        path = _write_temp(body)
        result = _gh(
            "issue",
            "create",
            "--title",
            ISSUE_TITLE,
            "--body-file",
            path,
            "--label",
            LABEL,
        )
        os.unlink(path)
        if result.returncode != 0:
            raise RuntimeError(f"gh issue create failed: {result.stderr[:300]}")
        return f"incidencia creada: {result.stdout.strip()}"

    issue = issues[0]
    number = str(issue.get("number"))
    previous = extract_signature(str(issue.get("body", "")), *_comment_texts(issue))
    if previous == str(report.get("signature")):
        return f"sin cambios ({len(report.get('alerts') or [])} alertas, misma firma) en #{number}"
    path = _write_temp(body)
    result = _gh("issue", "comment", number, "--body-file", path)
    os.unlink(path)
    if result.returncode != 0:
        raise RuntimeError(f"gh issue comment failed: {result.stderr[:300]}")
    return f"comentario añadido a #{number}"


def _close_all(report: Mapping[str, Any], text: str) -> str:
    closed: list[str] = []
    comment = build_recovery_comment(report, text)
    for issue in _open_issues():
        number = str(issue.get("number"))
        path = _write_temp(comment)
        commented = _gh("issue", "comment", number, "--body-file", path)
        os.unlink(path)
        if commented.returncode != 0:
            raise RuntimeError(f"gh issue comment failed: {commented.stderr[:300]}")
        result = _gh("issue", "close", number, "--reason", "completed")
        if result.returncode != 0:
            raise RuntimeError(f"gh issue close failed: {result.stderr[:300]}")
        closed.append(number)
    return "incidencia cerrada: #" + ", #".join(closed)


def publish(report: Mapping[str, Any], text: str) -> str:
    """Create, update or close the single tracking issue. Returns what it did."""

    _ensure_label()
    if report.get("alerts"):
        return _publish_alerts(report, text, _open_issues())
    issues = _open_issues()
    if not issues:
        return "sin alertas y sin incidencia abierta"
    return _close_all(report, text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publica el informe del watchdog (JSON por stdin) como incidencia"
    )
    parser.parse_args(argv)

    raw = sys.stdin.read()
    if not raw.strip():
        print("no llegó ningún informe por stdin", file=sys.stderr)
        return 2
    try:
        report = json.loads(raw)
    except ValueError:
        print("el informe por stdin no es JSON válido", file=sys.stderr)
        return 2
    if not isinstance(report, dict):
        print("el informe por stdin no es un objeto JSON", file=sys.stderr)
        return 2

    try:
        print(publish(report, render_text(report)))
    except RuntimeError as exc:
        print(f"error publicando la alerta: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
