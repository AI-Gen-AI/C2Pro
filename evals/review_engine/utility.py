"""Private human adjudication workbook; no public report contains findings."""

import os
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation

from .oracle import ROOT
from .scoring import Finding


def export_utility(
    root: Path, destination: Path, findings: tuple[Finding, ...]
) -> None:
    root = root.resolve(strict=True)
    parent = destination.parent.resolve(strict=True)
    if (
        root.is_relative_to(ROOT)
        or ROOT.is_relative_to(root)
        or not parent.is_relative_to(root)
        or destination.suffix.lower() != ".xlsx"
        or root.stat().st_mode & 0o077
        or parent.stat().st_mode & 0o077
    ):
        raise ValueError("private output root required")
    book = Workbook()
    sheet = book.active
    sheet.title = "Utility"
    sheet.append(
        [
            "finding",
            "control",
            "presence",
            "critical",
            "citations",
            "utility",
            "location_confirmation",
            "figures_match",
        ]
    )
    for f in findings:
        sheet.append(
            [
                f.key,
                f.control,
                f.presence.value,
                f.critical,
                "\n".join(c.text for c in f.citations),
                "PENDING",
                "PENDING",
                "PENDING",
            ]
        )
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    for column, values in (
        ("F", "PENDING,USEFUL,NOT_USEFUL,FALSE"),
        ("G", "PENDING,CONFIRMED,REJECTED"),
        ("H", "PENDING,MATCH,MISMATCH"),
    ):
        validation = DataValidation(
            type="list",
            formula1='"' + values + '"',
            allow_blank=False,
            showErrorMessage=True,
        )
        validation.errorStyle = "stop"
        sheet.add_data_validation(validation)
        validation.add(f"{column}2:{column}{max(2, sheet.max_row)}")
    sheet.freeze_panes = "A2"
    fd = os.open(
        parent / destination.name,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
        0o600,
    )
    try:
        with os.fdopen(fd, "wb") as file:
            book.save(file)
    except Exception:  # noqa: BLE001 - sanitize private spreadsheet errors
        (parent / destination.name).unlink(missing_ok=True)
        raise ValueError("private export failed") from None
    finally:
        book.close()
