"""Recreate any missing file of the synthetic golden calibration corpus.

The corpus is generated from ``tests/golden/calibration/catalogue.json`` by
``scripts/build_golden_dataset.py``. This script rewrites only the files that
are missing, which is what you want after a bad merge or a partial checkout.

Usage:
    python scripts/recreate_calibration_projects.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_golden_dataset as corpus  # noqa: E402


def recreate() -> int:
    entries = corpus.load_catalogue()
    missing = [entry for entry in entries if not corpus.corpus_path(entry).exists()]
    if not missing:
        print(f"nothing to do: {len(entries)} projects present")
        return 0
    written = corpus.write_corpus(missing)
    print(f"recreated {written} missing projects in {corpus.CORPUS_DIR}")
    return written


if __name__ == "__main__":
    recreate()
