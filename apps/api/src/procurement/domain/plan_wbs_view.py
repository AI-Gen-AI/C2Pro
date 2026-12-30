"""Group the unique purchase plan by the hierarchy of the approved WBS snapshot."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID

from src.procurement.domain.plan_projection import BranchCoverage, PlanRow, summarize_branch


@dataclass(frozen=True, slots=True)
class ApprovedPlanNode:
    node_id: UUID
    parent_id: UUID | None
    code: str
    name: str
    sort_order: int


@dataclass(frozen=True, slots=True)
class PurchaseBranch:
    node: ApprovedPlanNode
    depth: int
    package_ids: tuple[UUID, ...]
    coverage: BranchCoverage


def group_purchase_plan_by_wbs(
    *, plan: tuple[PlanRow, ...], nodes: Iterable[ApprovedPlanNode], links: Mapping[UUID, UUID],
) -> tuple[PurchaseBranch, ...]:
    """Initial scope: exactly one real approved node per package, never simulated multi-links."""
    index: dict[UUID, ApprovedPlanNode] = {}
    children: dict[UUID | None, list[ApprovedPlanNode]] = defaultdict(list)
    for node in nodes:
        if node.node_id in index:
            raise ValueError("duplicate node in approved WBS snapshot")
        index[node.node_id] = node
        children[node.parent_id].append(node)
    if any(parent is not None and parent not in index for parent in children):
        raise ValueError("orphan in approved WBS snapshot")
    for group in children.values():
        group.sort(key=lambda node: (node.sort_order, node.node_id))
    stack = [(node, 0) for node in reversed(children[None])]
    ordered: list[tuple[ApprovedPlanNode, int]] = []
    while stack:
        node, depth = stack.pop()
        ordered.append((node, depth))
        stack.extend((child, depth + 1) for child in reversed(children[node.node_id]))
    if len(ordered) != len(index):
        raise ValueError("cycle in approved WBS snapshot")
    plan_ids = {row.package.id for row in plan}
    if len(plan_ids) != len(plan) or plan_ids != links.keys() or set(links.values()) - index.keys():
        raise ValueError("the plan lacks an exact single approved link for each unique package")
    grouped: dict[UUID, list[PlanRow]] = defaultdict(list)
    for row in plan:
        target: UUID | None = links[row.package.id]
        while target is not None:
            grouped[target].append(row)
            target = index[target].parent_id
    return tuple(
        PurchaseBranch(node, depth, tuple(row.package.id for row in grouped[node.node_id]),
                       summarize_branch(grouped[node.node_id]))
        for node, depth in ordered
    )
