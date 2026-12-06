"""WP2 guard: no oracle anchor may leak into the review prompt or playbook.

Fails if any anchor quote or problem title of an evaluation oracle appears in the
rendered system prompt or the raw playbook, verbatim or as a shared run of
6 consecutive words (after lowercasing and stripping punctuation).
Only the synthetic Gate 0 oracle is in the repository; private oracles are checked
with ``evals/review_engine/check_oracle_leakage.py`` outside CI.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from src.core.ai.review.prompts.leakage import leaked_items
from src.core.ai.review.prompts.review_global_v1 import (
    PLAYBOOK_DIR,
    build_system_prompt,
    load_playbook,
)

pytestmark = pytest.mark.unit

_GATE0_ORACLE = (
    Path(__file__).resolve().parents[7] / "evals" / "fixtures" / "gate0" / "gate0_oracle.yaml"
)


def _gate0_texts() -> list[str]:
    data = yaml.safe_load(_GATE0_ORACLE.read_text(encoding="utf-8"))
    texts: list[str] = []
    for problem in data["problems"]:
        texts.extend(str(problem[k]) for k in ("anchor_quote", "title") if problem.get(k))
    return texts


def prompt_material() -> list[str]:
    """Every prompt text a review can send: core and fully composed prompts plus raw files."""
    files = sorted(PLAYBOOK_DIR.rglob("*.yaml"))
    packs = tuple(sorted(p.stem for p in (PLAYBOOK_DIR / "packs").glob("*.yaml")))
    composed = [
        build_system_prompt(load_playbook((), None)),
        build_system_prompt(load_playbook(packs, "es")),
    ]
    return composed + [f.read_text(encoding="utf-8") for f in files]


def test_detector_catches_a_planted_leak() -> None:
    prompt = "Revisa el contrato. La tasa de penalización es del 0,5 % diario sin tope alguno."
    oracle = ["la tasa de penalización es del 0,5 % diario sin tope", "texto ajeno"]
    assert leaked_items(oracle, [prompt]) == [0]


def test_gate0_oracle_does_not_leak_into_prompt_or_playbook() -> None:
    assert _GATE0_ORACLE.is_file(), _GATE0_ORACLE
    texts = _gate0_texts()
    assert texts
    leaked = leaked_items(texts, prompt_material())
    # Report only indexes, never the oracle text itself.
    assert leaked == [], f"oracle items leaking into prompt: {leaked}"
