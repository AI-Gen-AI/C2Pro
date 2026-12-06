"""Every text a review prompt can contain: all playbook files and every composition."""

from __future__ import annotations

from itertools import chain, combinations

from src.core.ai.review.prompts.review_global_v1 import (
    PLAYBOOK_DIR,
    build_system_prompt,
    load_playbook,
)

YAML_GLOB = "*.yaml"


def available_packs() -> tuple[str, ...]:
    return tuple(sorted(p.stem for p in (PLAYBOOK_DIR / "packs").glob(YAML_GLOB)))


def available_jurisdictions() -> tuple[str, ...]:
    return tuple(sorted(p.stem for p in (PLAYBOOK_DIR / "jurisdictions").glob(YAML_GLOB)))


def all_compositions() -> list[tuple[tuple[str, ...], str | None]]:
    packs = available_packs()
    pack_sets = chain.from_iterable(combinations(packs, k) for k in range(len(packs) + 1))
    return [(ps, j) for ps in pack_sets for j in (None, *available_jurisdictions())]


def all_prompt_material() -> list[str]:
    composed = [build_system_prompt(load_playbook(ps, j)) for ps, j in all_compositions()]
    files = [f.read_text(encoding="utf-8") for f in sorted(PLAYBOOK_DIR.rglob(YAML_GLOB))]
    return composed + files


def taxonomy_labels() -> set[str]:
    """Control ids and names: shared with any oracle by design, never a leak."""
    labels: set[str] = set()
    for control in load_playbook().controls:
        labels.update({str(control["id"]), str(control["name"])})
    return labels
