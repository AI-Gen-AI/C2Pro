"""Deterministic Health schedule rows from the exact reviewed bytes."""

import csv
import io
from datetime import date, datetime
from typing import Any, Literal

from src.health.domain.source_approval import ApprovedScheduleRow

_MAX_ROWS = 5000


def _explicit_date(value: Any) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is not None or value.time() != datetime.min.time():
            raise ValueError("schedule dates must be calendar dates")
        return value.date()
    if isinstance(value, date):
        return value
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("schedule dates must use YYYY-MM-DD")
    return parsed


def csv_schedule_rows(data: bytes, role: str) -> tuple[ApprovedScheduleRow, ...]:
    # A source-only CSV accepts exact literal headers and dates. No formula or
    # free-text dependency is promoted into a calendar date.
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    baseline = role == "schedule_baseline"
    date_column = "Fecha de referencia" if baseline else "Fecha"
    keys = {"Hito", date_column} if baseline else {"Hito", date_column, "Dato"}
    fields = reader.fieldnames or []
    if not keys <= set(fields) or len(set(fields)) != len(fields):
        raise ValueError("unrecognized schedule CSV header")
    rows: list[ApprovedScheduleRow] = []
    for row in reader:
        if len(rows) == _MAX_ROWS or None in row or any(v is None for v in row.values()):
            raise ValueError("invalid schedule CSV row")
        kind: Literal["actual", "forecast", "reference"] = "reference"
        if not baseline:
            meaning = row["Dato"].strip().casefold()
            if meaning.startswith("fecha real"):
                kind = "actual"
            elif meaning.startswith("fecha prevista"):
                kind = "forecast"
            else:
                raise ValueError(
                    "each forecast row must explicitly identify a date as forecast or actual"
                )
        rows.append(
            ApprovedScheduleRow(
                key=row["Hito"],
                date=_explicit_date(row[date_column]),
                locator=f"CSV línea {reader.line_num}",
                basis=kind,
            )
        )
    return _unique(rows)


def xlsx_schedule_rows(rows: list[dict[str, Any]], role: str) -> tuple[ApprovedScheduleRow, ...]:
    result = []
    for row in rows:
        key = row.get("source_milestone_id") or row.get("source_activity_id")
        if not key:
            continue
        result.append(
            ApprovedScheduleRow(
                key=key,
                date=_explicit_date(row.get("end_date")),
                locator=row["source_locator"],
                basis="reference" if role == "schedule_baseline" else "forecast",
            )
        )
    return _unique(result)


def _unique(rows: list[ApprovedScheduleRow]) -> tuple[ApprovedScheduleRow, ...]:
    if not rows or len(rows) > _MAX_ROWS or len({r.key for r in rows}) != len(rows):
        raise ValueError("schedule must contain unique literal milestone rows")
    return tuple(rows)
