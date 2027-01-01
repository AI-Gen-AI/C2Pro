from dataclasses import replace
from datetime import date, timedelta
from uuid import UUID

import pytest

from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_status_risk import PackageStatus
from src.procurement.domain.plan_projection import (
    Coverage,
    PlanPackage,
    PurchaseBand,
    PurchasePolicy,
    project_purchase_plan,
    summarize_branch,
)

AS_OF = date(2026, 12, 26)
SOURCE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "confirmation:1")


def _package(number, *, status=PackageStatus.PENDING_OFFERS, days=None, duration=12, critical=False, evidence=False):
    limit = DeadlineValue(AS_OF + timedelta(days=days), (SOURCE,)) if days is not None else None
    return PlanPackage(UUID(int=number), f"COM-{number:02}", status, evidence, limit, duration, critical)


def _rows(*packages, policy=PurchasePolicy()):
    return project_purchase_plan(packages, as_of=AS_OF, policy=policy)


@pytest.mark.parametrize(("days", "critical", "duration", "expected"), [
    (-1, False, 12, PurchaseBand.LATE), (0, False, 12, PurchaseBand.TIGHT),
    (2, False, 12, PurchaseBand.TIGHT), (3, False, 12, PurchaseBand.ON_TIME),
    (3, False, 13, PurchaseBand.TIGHT), (2, False, 4, PurchaseBand.TIGHT),
    (5, True, 12, PurchaseBand.TIGHT), (6, True, 12, PurchaseBand.ON_TIME),
    (6, None, 12, None), (0, False, None, None),
])
def test_proportional_policy_uses_strict_boundary(days, critical, duration, expected):
    row, = _rows(_package(1, days=days, duration=duration, critical=critical))
    assert row.band == expected
    assert row.days_remaining == days


def test_project_policy_can_replace_the_defaults():
    row, = _rows(_package(1, days=2, duration=12), policy=PurchasePolicy(10, 20, 1))
    assert row.band == PurchaseBand.ON_TIME
    with pytest.raises(ValueError, match="invalid purchase deadline policy"):
        PurchasePolicy(60, 25, 3)


def test_missing_evidence_cannot_classify_urgency():
    """Sin fuentes no hay límite que enseñar: ni días, ni banda, ni urgencia."""

    package = replace(_package(1), buy_by=DeadlineValue(AS_OF - timedelta(days=1), ()))
    row, = _rows(package)
    assert row.days_remaining is None and row.band is None
    assert summarize_branch([row]).first_open_limit is None


def test_an_estimated_limit_does_count_for_the_urgency_but_stays_marked():
    """Regla del orquestador: si hay límite, aunque sea estimado, se evalúa por fecha."""

    estimated = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:1")
    package = replace(_package(1), buy_by=DeadlineValue(AS_OF - timedelta(days=1), (estimated,)))
    row, = _rows(package)
    assert row.days_remaining == -1 and row.band is PurchaseBand.LATE
    assert row.package.limit_is_estimate is True
    assert row.package.confirmed_limit is None
    assert summarize_branch([row]).first_open_limit is row


def test_the_order_follows_the_limit_that_is_shown_not_only_the_confirmed_one():
    """Un estimado anterior tiene que ir delante de un confirmado posterior.

    Con el orden por la fecha confirmada, el paquete sin confirmar caía al final (fecha máxima) y
    la lista contradecía la fecha que enseña cada fila.
    """

    estimated = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:1")
    with_estimate = replace(
        _package(2, days=-3), buy_by=DeadlineValue(AS_OF + timedelta(days=-3), (estimated,))
    )
    confirmed = _package(1, days=-1)
    rows = _rows(with_estimate, confirmed)
    assert [r.package.reference for r in rows] == ["COM-02", "COM-01"]
    assert summarize_branch(rows).first_open_limit == rows[0]
    assert rows[0].package.limit_is_estimate is True


def test_wbs_branch_uses_earliest_open_overdue_not_purchased_or_upcoming():
    purchased = _package(1, status=PackageStatus.ORDER_ISSUED, days=-7, evidence=True)
    offers = _package(2, status=PackageStatus.IN_OFFERS, days=3, duration=14)
    awarded = _package(3, status=PackageStatus.AWARDED, days=-2)
    late, tight, done = _rows(offers, purchased, awarded, awarded)
    assert [r.package.reference for r in (late, tight, done)] == ["COM-03", "COM-02", "COM-01"]
    assert [r.band for r in (late, tight, done)] == [PurchaseBand.LATE, PurchaseBand.TIGHT, None]
    branch = summarize_branch([tight, done, late, late])
    assert branch.state == Coverage.PARTIAL
    assert branch.outstanding == (late, tight)
    assert branch.first_open_limit == late
    assert branch.first_open_limit.days_remaining == -2


def test_coverage_states_never_equate_offers_award_or_unverified_issue_with_purchase():
    pending = _package(1)
    offers = _package(2, status=PackageStatus.IN_OFFERS)
    awarded = _package(3, status=PackageStatus.AWARDED)
    issued = _package(4, status=PackageStatus.ORDER_ISSUED, evidence=True)
    unverified = _package(5, status=PackageStatus.RECEIVED_ON_SITE)
    assert summarize_branch(_rows()).state == Coverage.NO_PURCHASES
    assert summarize_branch(_rows(pending)).state == Coverage.PENDING
    assert summarize_branch(_rows(offers)).state == Coverage.IN_PROGRESS
    assert summarize_branch(_rows(awarded, pending)).state == Coverage.IN_PROGRESS
    assert summarize_branch(_rows(issued)).state == Coverage.COVERED
    assert summarize_branch(_rows(issued, unverified)).state == Coverage.PARTIAL
    assert summarize_branch(_rows(pending, unverified)).state is None


def test_contradictory_copies_are_not_silently_collapsed():
    first = _package(1)
    second = replace(first, status=PackageStatus.AWARDED)
    with pytest.raises(ValueError, match="conflicting versions"):
        _rows(first, second)
    with pytest.raises(ValueError, match="conflicting versions"):
        summarize_branch((*_rows(first), *_rows(second)))
