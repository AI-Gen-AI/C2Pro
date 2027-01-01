import json
from pathlib import Path

import pytest
from evals.review_engine.oracle import FIELDS, load_gate0, load_private
from evals.review_engine.scoring import Citation, Finding, Presence
from evals.review_engine.utility import export_utility
from openpyxl import Workbook, load_workbook

pytestmark = pytest.mark.unit


def build_synthetic(root: Path, invalid=None):
    root.chmod(0o700)
    columns = sorted(FIELDS)
    config = root / "synthetic-schema.json"
    config.write_text(
        json.dumps(
            {
                "sheet": "Synthetic",
                "header_row": 1,
                "expected_rows": 2,
                "columns": {
                    key: {"index": i + 1, "header": "test_" + key} for i, key in enumerate(columns)
                },
            }
        )
    )
    config.chmod(0o600)
    book = Workbook()
    sheet = book.active
    sheet.title = "Synthetic"
    sheet.append(["test_" + key for key in columns])
    rows = [
        {
            "control": "A",
            "dimension": "D",
            "present": "SI",
            "critical": "NO",
            "page": 2,
            "clause": "1.1",
            "anchor": "fictitious anchor",
            "expected_figures": 123,
        },
        {"control": "B", "dimension": "D", "present": "NO", "critical": "SI"},
    ]
    if invalid == "duplicate":
        rows[1]["control"] = "A"
    if invalid == "formula":
        rows[1]["present"] = "=1+1"
    if invalid == "truth":
        rows[1]["present"] = "MAYBE"
    if invalid == "page":
        rows[0]["page"] = "2-4"
    if invalid == "count":
        rows.pop()
    for row in rows:
        sheet.append([row.get(key) for key in columns])
    if invalid == "header":
        sheet.cell(1, 1, "bad header")
    path = root / "synthetic.xlsx"
    book.save(path)
    book.close()
    path.chmod(0o600)
    return path, config


def test_private_loader_reads_independent_truth(tmp_path):
    p, c = build_synthetic(tmp_path)
    a, b = load_private(p, c, tmp_path)
    assert a.key == "A" and a.present and not a.critical and a.page == 2
    assert a.figures == "123" and a.dimension == "D"
    assert not b.present and b.critical and b.page is None


@pytest.mark.parametrize("kind", ["duplicate", "formula", "truth", "count", "header"])
def test_private_loader_rejects_invalid(kind, tmp_path):
    p, c = build_synthetic(tmp_path, kind)
    with pytest.raises(ValueError, match="invalid private oracle or schema"):
        load_private(p, c, tmp_path)


def test_ambiguous_page_never_inferred(tmp_path):
    p, c = build_synthetic(tmp_path, "page")
    a, _ = load_private(p, c, tmp_path)
    assert a.page is None


def test_private_permissions_required(tmp_path):
    p, c = build_synthetic(tmp_path)
    p.chmod(0o644)
    with pytest.raises(ValueError):
        load_private(p, c, tmp_path)


def test_gate0_only_contract_problems():
    problems = load_gate0()
    assert len(problems) == 10
    assert all(p.key.startswith("P") for p in problems)
    assert any(p.related for p in problems)


def test_private_export_has_no_formula_and_does_not_overwrite(tmp_path):
    tmp_path.chmod(0o700)
    dest = tmp_path / "synthetic-utility.xlsx"
    f = Finding("=1+1", "A", Presence.PRESENT, True, (Citation("=2+2", True),))
    export_utility(tmp_path, dest, (f,))
    assert dest.stat().st_mode & 0o777 == 0o600
    book = load_workbook(dest)
    sheet = book.active
    assert sheet["A2"].value == "=1+1" and sheet["A2"].data_type == "s"
    assert sheet["E2"].value == "=2+2" and sheet["E2"].data_type == "s"
    assert len(sheet.data_validations.dataValidation) == 3
    book.close()
    with pytest.raises(FileExistsError):
        export_utility(tmp_path, dest, (f,))
