"""Plan a combined WBS draft without writing or inferring correspondences.

Import references and proposal references are separate namespaces. Only an
explicit human placement can add a source-backed proposal package to the tree.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.wbs.domain.governance import ControlLevel
from src.wbs.proposals.contracts import WBSInitialProposal, WBSProposedNode


class CombinationInvalid(ValueError):
    """The complete selection cannot be added to the frozen import."""


@dataclass(frozen=True, slots=True)
class Placement:
    proposal_ref: str
    parent_import_ref: str | None


@dataclass(frozen=True, slots=True)
class ProposedAddition:
    node: WBSProposedNode
    parent_import_ref: str | None
    code: str


def _code_key(code: str) -> str:
    return unicodedata.normalize("NFC", code).strip().casefold()


def plan_additions(
    *,
    rows: Sequence[Mapping[str, Any]],
    proposal: WBSInitialProposal,
    placements: Sequence[Placement],
    max_levels: int,
) -> tuple[ProposedAddition, ...]:
    """Validate all placements before creating a draft. ``rows`` are parent-first.

    Each suggestion must be a real package with approved-source references.
    Group headings in the proposal are comparison context, not additions.
    Locations are either a real imported container or the implicit root.
    """
    if not placements:
        raise CombinationInvalid("WBS_COMBINATION_SELECTION_REQUIRED")
    if not (1 <= max_levels <= 5) or proposal.provider != "deterministic" or not rows:
        raise CombinationInvalid("WBS_COMBINATION_INVALID_SOURCE")

    depth: dict[str, int] = {}
    work_packages: set[str] = set()
    used_codes: set[str] = set()
    for row in rows:
        ref, parent = row["source_ref"], row.get("parent_source_ref")
        if ref in depth or (parent is not None and parent not in depth):
            raise CombinationInvalid("WBS_COMBINATION_INVALID_IMPORT_HIERARCHY")
        level = 1 if parent is None else depth[parent] + 1
        if level > max_levels:
            raise CombinationInvalid("WBS_COMBINATION_DEPTH_LIMIT")
        depth[ref] = level
        if row.get("control_level") == ControlLevel.WORK_PACKAGE:
            work_packages.add(ref)
        if code := row.get("normalized_code"):
            key = _code_key(code)
            if key in used_codes:
                raise CombinationInvalid("WBS_COMBINATION_DUPLICATE_CODE")
            used_codes.add(key)

    eligible = {
        node.ref: node for node in proposal.nodes if node.work_package and node.origins
    }
    selected: dict[str, str | None] = {}
    for value in placements:
        ref, target = value.proposal_ref, value.parent_import_ref
        if ref in selected:
            raise CombinationInvalid("WBS_COMBINATION_DUPLICATE_SELECTION")
        if ref not in eligible:
            raise CombinationInvalid("WBS_COMBINATION_INVALID_SUGGESTION")
        if target is not None:
            if target not in depth or target in work_packages:
                raise CombinationInvalid("WBS_COMBINATION_INVALID_PLACEMENT")
            if depth[target] >= max_levels:
                raise CombinationInvalid("WBS_COMBINATION_DEPTH_LIMIT")
        selected[ref] = target

    additions: list[ProposedAddition] = []
    next_code = 1
    for node in proposal.nodes:
        if node.ref not in selected:
            continue
        # Server-created codes are stable in proposal order and cannot replace imported codes.
        while (new_code := f"PROP-{next_code}").casefold() in used_codes:
            next_code += 1
        additions.append(ProposedAddition(node, selected[node.ref], new_code))
        next_code += 1
    return tuple(additions)
