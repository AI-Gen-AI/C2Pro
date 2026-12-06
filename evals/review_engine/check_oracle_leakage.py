"""Private check: does any item of a (private) oracle leak into the review prompt?

Run outside CI, where the oracle lives (never commit the oracle):

    cd apps/api && PYTHONPATH=. python ../../evals/review_engine/check_oracle_leakage.py \
        --oracle /private/path/oracle.xlsx

Reads every text cell (xlsx) or every string value (yaml), and
prints only counts and positions (sheet/row or item index) — never oracle text.
Exit code 1 if anything leaks.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from src.core.ai.review.prompts.leakage import leaked_items, short_item_leaks
from src.core.ai.review.prompts.material import all_prompt_material, taxonomy_labels

# Every text value is checked: 6+ words by shared 6-word runs, shorter ones by
# whole-phrase containment. Exempt by declaration only: the xlsx header row, columns
# whose header is an enumeration (ids, SI/NO, dimensions, pages), yaml enumeration keys,
# taxonomy labels and shared enumeration values (see leakage.short_item_leaks).
MIN_WORDS = 1
ENUM_HEADERS = {
    "control",
    "tipo",
    "crítico",
    "critico",
    "dimensión",
    "dimension",
    "prioridad revisión",
    "coincidencia openai/claude",
    "pág openai",
    "pág claude",
    "► presente (si/no)",
    "► crítico (si/no)",
    "► página pdf",
}
ENUM_KEYS = {
    "id",
    "category",
    "severity",
    "document",
    "page",
    "pages",
    "file",
    "files",
    "schema",
    "synthetic",
    "page_convention",
    "perspective",
    "notice",
}
ALLOWED_SUFFIXES = {".yaml", ".yml", ".xlsx"}


def _yaml_strings(node: Any, path: str, out: list[tuple[str, str]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key) not in ENUM_KEYS:
                _yaml_strings(value, f"{path}.{key}", out)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            _yaml_strings(value, f"{path}[{i}]", out)
    elif isinstance(node, str) and len(node.split()) >= MIN_WORDS:
        out.append((path, node))


def _checked_oracle_path(raw: str) -> Path:
    """Operator-supplied local file; only an existing .yaml/.yml/.xlsx regular file."""
    path = Path(raw).expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise SystemExit("oracle must be an existing .yaml, .yml or .xlsx file")
    return path


def _oracle_texts(path: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if path.suffix.lower() in {".yaml", ".yml"}:
        _yaml_strings(yaml.safe_load(path.read_text(encoding="utf-8")), "$", out)
        return out
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    for sheet in workbook.worksheets:
        rows = list(sheet.iter_rows())
        if not rows:
            continue
        headers = [str(c.value or "").strip().lower() for c in rows[0]]
        skip_cols = {i for i, h in enumerate(headers) if h in ENUM_HEADERS}
        for row in rows[1:]:
            for i, cell in enumerate(row):
                if i in skip_cols or not isinstance(cell.value, str):
                    continue
                if len(cell.value.split()) >= MIN_WORDS:
                    out.append((f"{sheet.title}!{cell.coordinate}", cell.value))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--oracle", required=True)
    args = parser.parse_args()
    items = _oracle_texts(_checked_oracle_path(args.oracle))
    prompt_material = all_prompt_material()
    texts = [text for _, text in items]
    leaked = sorted(
        set(leaked_items(texts, prompt_material))
        | set(short_item_leaks(texts, prompt_material, taxonomy_labels()))
    )
    print(f"oracle_items_checked={len(items)} leaked={len(leaked)}")
    for idx in leaked:
        print(f"LEAK at {items[idx][0]}")
    return 1 if leaked else 0


if __name__ == "__main__":
    sys.exit(main())
