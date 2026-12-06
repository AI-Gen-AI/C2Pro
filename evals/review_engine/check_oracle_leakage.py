"""Private check: does any item of a (private) oracle leak into the review prompt?

Run outside CI, where the oracle lives (never commit the oracle):

    cd apps/api && PYTHONPATH=. python ../../evals/review_engine/check_oracle_leakage.py \
        --oracle /private/path/oracle.xlsx

Reads every text cell (xlsx) or every string value (yaml) of at least 6 words, and
prints only counts and positions (sheet/row or item index) — never oracle text.
Exit code 1 if anything leaks.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from src.core.ai.review.prompts.leakage import leaked_items
from src.core.ai.review.prompts.review_global_v1 import (
    PLAYBOOK_DIR,
    build_system_prompt,
    load_playbook,
)

# Items under 6 words are taxonomy labels (e.g. EPC control names), which the
# playbook shares with the oracle by design; answers and anchor quotes are longer.
MIN_WORDS = 6
YAML_GLOB = "*.yaml"
ALLOWED_SUFFIXES = {".yaml", ".yml", ".xlsx"}


def _yaml_strings(node: Any, path: str, out: list[tuple[str, str]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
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
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and len(cell.value.split()) >= MIN_WORDS:
                    out.append((f"{sheet.title}!{cell.coordinate}", cell.value))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--oracle", required=True)
    args = parser.parse_args()
    items = _oracle_texts(_checked_oracle_path(args.oracle))
    packs = tuple(sorted(p.stem for p in (PLAYBOOK_DIR / "packs").glob(YAML_GLOB)))
    jurisdictions = sorted(p.stem for p in (PLAYBOOK_DIR / "jurisdictions").glob(YAML_GLOB))
    prompt_material = [build_system_prompt(load_playbook())]
    prompt_material += [build_system_prompt(load_playbook(packs, j)) for j in jurisdictions]
    prompt_material += [
        f.read_text(encoding="utf-8") for f in sorted(PLAYBOOK_DIR.rglob(YAML_GLOB))
    ]
    leaked = leaked_items([text for _, text in items], prompt_material)
    print(f"oracle_items_checked={len(items)} leaked={len(leaked)}")
    for idx in leaked:
        print(f"LEAK at {items[idx][0]}")
    return 1 if leaked else 0


if __name__ == "__main__":
    sys.exit(main())
