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

from src.core.ai.review.prompts.leakage import leaked_items, short_item_leaks
from src.core.ai.review.prompts.material import (
    all_compositions,
    all_prompt_material,
    taxonomy_labels,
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


def test_detector_catches_a_planted_leak() -> None:
    prompt = "Revisa el contrato. La tasa de penalización es del 0,5 % diario sin tope alguno."
    oracle = ["la tasa de penalización es del 0,5 % diario sin tope", "texto ajeno"]
    assert leaked_items(oracle, [prompt]) == [0]


def test_gate0_oracle_does_not_leak_into_prompt_or_playbook() -> None:
    assert _GATE0_ORACLE.is_file(), _GATE0_ORACLE
    texts = _gate0_texts()
    assert texts
    material = all_prompt_material()
    leaked = leaked_items(texts, material)
    leaked += short_item_leaks(texts, material, taxonomy_labels())
    # Report only indexes, never the oracle text itself.
    assert leaked == [], f"oracle items leaking into prompt: {leaked}"


def test_every_pack_and_jurisdiction_composition_is_covered() -> None:
    compositions = all_compositions()
    assert ((), None) in compositions
    assert (("energia_planta",), None) in compositions
    assert ((), "es") in compositions
    assert (("energia_planta",), "es") in compositions


def test_short_items_leak_unless_they_are_taxonomy_labels() -> None:
    prompt = ["Penalizaciones sin tope del 10 % para Acme Energy. Seguros y fianzas. SI, página 7"]
    oracle = [
        "penalizaciones sin tope",
        "Seguros y fianzas",
        "SI",
        "7",
        "10 %",
        "Acme Energy",
        "para",
    ]
    assert short_item_leaks(oracle, prompt, allowed={"Seguros y fianzas"}) == [0, 4, 5]
