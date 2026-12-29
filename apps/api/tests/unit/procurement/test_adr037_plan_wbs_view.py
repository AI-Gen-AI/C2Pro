from datetime import date
from uuid import UUID

import pytest

from src.procurement.domain.package_status_risk import PackageStatus
from src.procurement.domain.plan_projection import (
    Coverage,
    PlanPackage,
    PurchasePolicy,
    project_purchase_plan,
)
from src.procurement.domain.plan_wbs_view import ApprovedPlanNode, group_purchase_plan_by_wbs

ROOT, LEFT, RIGHT, EMPTY, PURCHASED, OPEN = (UUID(int=i) for i in range(1, 7))
PHASE = ApprovedPlanNode(ROOT, None, "1", "Montaje", 0)
PIPES = ApprovedPlanNode(LEFT, ROOT, "1.1", "Tuberías", 0)
STEEL = ApprovedPlanNode(RIGHT, ROOT, "1.2", "Estructuras", 1)
CLOSE = ApprovedPlanNode(EMPTY, None, "2", "Cierre", 1)
PLAN = project_purchase_plan([
    PlanPackage(PURCHASED, "COM-01", PackageStatus.ORDER_ISSUED, has_issue_evidence=True),
    PlanPackage(OPEN, "COM-02", PackageStatus.IN_OFFERS),
], as_of=date(2026, 12, 26), policy=PurchasePolicy())


def test_branch_filter_includes_descendants_with_one_copy_and_exact_approved_node_display():
    root, pipes, steel, close = group_purchase_plan_by_wbs(
        plan=PLAN, nodes=(CLOSE, STEEL, PIPES, PHASE), links={PURCHASED: RIGHT, OPEN: LEFT},
    )
    assert root.node.code == "1" and root.node.name == "Montaje" and root.depth == 0
    assert root.package_ids == (PURCHASED, OPEN)
    assert root.coverage.state == Coverage.PARTIAL
    assert pipes.depth == 1 and pipes.package_ids == (OPEN,) and pipes.coverage.state == Coverage.IN_PROGRESS
    assert steel.coverage.state == Coverage.COVERED
    assert close.coverage.state == Coverage.NO_PURCHASES


def test_link_outside_the_snapshot_or_missing_is_not_silently_ignored():
    for links in ({OPEN: LEFT}, {PURCHASED: RIGHT, OPEN: UUID(int=99)}):
        with pytest.raises(ValueError, match="exact single approved link"):
            group_purchase_plan_by_wbs(plan=PLAN, nodes=(PHASE, PIPES, STEEL), links=links)


def test_incomplete_or_cyclic_tree_is_rejected():
    with pytest.raises(ValueError, match="orphan"):
        group_purchase_plan_by_wbs(plan=(), nodes=(PIPES,), links={})
    cyclic = ApprovedPlanNode(ROOT, LEFT, "1", "Montaje", 0)
    with pytest.raises(ValueError, match="cycle"):
        group_purchase_plan_by_wbs(plan=(), nodes=(cyclic, PIPES), links={})
