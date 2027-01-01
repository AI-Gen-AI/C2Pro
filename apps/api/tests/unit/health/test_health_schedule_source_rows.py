"""CSV is a literal, schedule-specific source, not another analysis format."""

from datetime import date

import pytest

from src.documents.domain.models import DocumentType
from src.documents.domain.upload_policy import (
    UploadFormatError,
    is_health_schedule_csv,
    require_upload_extension,
)
from src.health.adapters.schedule_source_rows import csv_schedule_rows


def test_schedule_csv_literal_forecasts_and_actuals_are_distinct() -> None:
    rows = csv_schedule_rows(
        b"Hito,Fecha,Dato\nINICIO,2025-06-01,fecha real propuesta\nFIN,2026-01-15,fecha prevista fija\n",
        "schedule_forecast",
    )
    assert [(row.key, row.date, row.basis, row.locator) for row in rows] == [
        ("INICIO", date(2025, 6, 1), "actual", "CSV línea 2"),
        ("FIN", date(2026, 1, 15), "forecast", "CSV línea 3"),
    ]


@pytest.mark.parametrize(
    "rows",
    [
        "FIN,2026-01-15,desconocida\n",
        "FIN,=SUM(A1),fecha prevista\n",
        "FIN,2026-01-15,fecha prevista\nFIN,2026-01-16,fecha prevista\n",
    ],
)
def test_invalid_schedule_csv_does_not_approve_a_date(rows: str) -> None:
    with pytest.raises(ValueError):
        csv_schedule_rows(("Hito,Fecha,Dato\n" + rows).encode(), "schedule_forecast")


def test_only_schedule_csv_uses_the_new_source_only_path() -> None:
    require_upload_extension(DocumentType.SCHEDULE, ".csv")
    assert is_health_schedule_csv(DocumentType.SCHEDULE, "fuente.CSV")
    assert not is_health_schedule_csv(DocumentType.SCHEDULE, "fuente.xlsx")
    for family in (DocumentType.CONTRACT, DocumentType.BUDGET):
        assert not is_health_schedule_csv(family, "fuente.csv")
        with pytest.raises(UploadFormatError):
            require_upload_extension(family, ".csv")
