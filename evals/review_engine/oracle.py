"""Runtime-only oracle loading; never log workbook contents or paths."""

import json
from pathlib import Path

import yaml
from openpyxl import load_workbook

from .scoring import Anchor, Control

ROOT = Path(__file__).resolve().parents[2]
FIELDS = {
    "control",
    "dimension",
    "present",
    "critical",
    "page",
    "clause",
    "anchor",
    "expected_figures",
    "notes",
}


def private_file(path: Path, root: Path) -> Path:
    root = root.resolve(strict=True)
    path = path.resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(ROOT) or ROOT.is_relative_to(root):
        raise ValueError("private root must be separate from repository")
    if (
        not path.is_relative_to(root)
        or not path.is_file()
        or root.stat().st_mode & 0o077
        or path.stat().st_mode & 0o077
    ):
        raise ValueError("file not in private root")
    return path


def text(value: object) -> str:
    return "" if value is None else str(value).strip()


def truth(value: object) -> bool:
    value = text(value).casefold()
    if value in ("si", "s\u00ed"):
        return True
    if value == "no":
        return False
    raise ValueError("invalid truth value")


def page(value: object) -> int | None:
    raw = text(value)
    if raw.isascii() and raw.isdecimal() and int(raw) > 0:
        return int(raw)
    return None


def load_private(path: Path, config_path: Path, root: Path) -> tuple[Control, ...]:
    book = None
    try:
        path = private_file(path, root)
        config = json.loads(private_file(config_path, root).read_text(encoding="utf-8"))
        columns = config["columns"]
        indexes = [v["index"] for v in columns.values()]
        if set(columns) != FIELDS or len(set(indexes)) != len(FIELDS):
            raise ValueError
        if any(type(i) is not int or not 1 <= i <= 16384 for i in indexes):
            raise ValueError
        if any(
            type(config[k]) is not int or config[k] < 1
            for k in ("header_row", "expected_rows")
        ):
            raise ValueError
        if path.suffix.casefold() != ".xlsx":
            raise ValueError
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        sheet = book[config["sheet"]]
        rows = sheet.iter_rows(min_row=config["header_row"], max_col=max(indexes))
        header = next(rows)
        if any(header[v["index"] - 1].value != v["header"] for v in columns.values()):
            raise ValueError
        result = []
        seen = set()
        for row in rows:
            cells = {k: row[v["index"] - 1] for k, v in columns.items()}
            if any(cell.data_type in ("f", "e") for cell in cells.values()):
                raise ValueError
            values = {k: cell.value for k, cell in cells.items()}
            if not any(text(v) for v in values.values()):
                continue
            key = text(values["control"])
            if not key or not text(values["dimension"]) or key.casefold() in seen:
                raise ValueError
            seen.add(key.casefold())
            result.append(
                Control(
                    key,
                    truth(values["present"]),
                    truth(values["critical"]),
                    text(values["anchor"]),
                    text(values["clause"]),
                    page(values["page"]),
                    text(values["expected_figures"]),
                    text(values["dimension"]),
                )
            )
        if len(result) != config["expected_rows"]:
            raise ValueError
        return tuple(result)
    except Exception:  # noqa: BLE001 - sanitize private spreadsheet errors
        raise ValueError("invalid private oracle or schema") from None
    finally:
        if book is not None:
            book.close()


def load_gate0() -> tuple[Control, ...]:
    path = ROOT / "evals/fixtures/gate0/gate0_oracle.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data["synthetic"] is not True:
        raise ValueError("expected synthetic fixture")
    problems = tuple(
        Control(
            key=p["id"],
            present=True,
            critical=p["severity"] == "CRITICAL",
            anchor=p.get("anchor_quote") or "",
            clause=text(p.get("clause")),
            page=page(p.get("page")),
            related=tuple(
                Anchor(
                    text(a.get("anchor_quote")),
                    text(a.get("clause")),
                    page(a.get("page")),
                )
                for a in p.get("related_anchors", ())
                if a["document"] == data["documents"]["contract"]["file"]
            ),
        )
        for p in data["problems"]
        if p["document"] == data["documents"]["contract"]["file"]
    )
    if len(problems) != data["acceptance"]["contract_problems_total"]:
        raise ValueError("unexpected synthetic problem count")
    return problems
