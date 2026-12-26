from datetime import date

import pytest

from src.procurement.domain.package_deadlines import (
    FulfillmentStage as Stage,
)
from src.procurement.domain.package_deadlines import (
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    Route,
    RouteStep,
    TimingEvidence,
    calculate_package_deadlines,
)

SITE_SOURCE = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "Cronograma!B9")
USER_SOURCE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "plan:42")
VENDOR_SOURCE = TimingEvidence(ProcurementTimingOrigin.SUPPLIER_CONFIRMED, "supplier:confirmation-3")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "proposal:12")
SITE = OnSiteDate(date(2027, 2, 15), SITE_SOURCE)
NA = NotApplicable(USER_SOURCE)


def _route(**overrides):
    return Route({
        Stage.FABRICATION: RouteStep(ProcurementDuration(10, USER_SOURCE), ()),
        Stage.INSPECTION_OR_FAT: RouteStep(ProcurementDuration(4, VENDOR_SOURCE), (Stage.FABRICATION,)),
        Stage.CUSTOMS: RouteStep(ProcurementDuration(6, USER_SOURCE), (Stage.FABRICATION,)),
        Stage.TRANSPORT: RouteStep(ProcurementDuration(3, USER_SOURCE), (Stage.INSPECTION_OR_FAT, Stage.CUSTOMS)),
        **overrides,
    }, order_evidence=USER_SOURCE)


def test_explicit_overlap_counts_only_the_longest_path_and_preserves_exact_sources():
    dates = calculate_package_deadlines(
        on_site=SITE, route=_route(), request_offers=ProcurementDuration(5, USER_SOURCE),
        award=ProcurementDuration(2, ESTIMATE),
    )
    assert dates.missing_inputs == ()
    assert dates.award_by.value == date(2027, 1, 27)  # 10 + max(4, 6) + 3 calendar days
    assert dates.request_offers_by.value == date(2027, 1, 20)
    assert dates.award_by.sources == (SITE_SOURCE, USER_SOURCE, VENDOR_SOURCE)
    assert not dates.award_by.is_estimate
    assert dates.request_offers_by.sources == (SITE_SOURCE, USER_SOURCE, VENDOR_SOURCE, ESTIMATE)
    assert dates.request_offers_by.is_estimate


def test_missing_offer_duration_does_not_remove_the_independently_supported_award_date():
    dates = calculate_package_deadlines(on_site=SITE, route=_route(), request_offers=None, award=NA)
    assert dates.missing_inputs == ("request_offers",)
    assert dates.award_by.value == date(2027, 1, 27)
    assert dates.request_offers_by is None


def test_explicitly_not_applicable_is_not_missing_and_does_not_invent_a_duration():
    dates = calculate_package_deadlines(
        on_site=SITE, route=Route(dict.fromkeys(Stage, NA), order_evidence=None),
        request_offers=NA, award=ProcurementDuration(0, USER_SOURCE),
    )
    assert dates.missing_inputs == ()
    assert dates.award_by.value == dates.request_offers_by.value == SITE.value
    assert dates.request_offers_by.sources == (SITE_SOURCE, USER_SOURCE)


def test_missing_delivery_details_fail_closed_instead_of_assuming_parallelism_or_zero_days():
    route = Route({
        Stage.FABRICATION: RouteStep(ProcurementDuration(3, ESTIMATE), None),
        Stage.INSPECTION_OR_FAT: NA,
        Stage.CUSTOMS: None,
        Stage.TRANSPORT: NA,
    }, order_evidence=None)
    dates = calculate_package_deadlines(on_site=None, route=route, request_offers=None, award=None)
    assert dates.award_by is None and dates.request_offers_by is None
    assert set(dates.missing_inputs) == {
        "required_on_site", "fabrication.predecessors", "customs", "delivery_order_evidence", "request_offers", "award",
    }


@pytest.mark.parametrize(
    ("route", "message"),
    [
        (_route(fabrication=RouteStep(ProcurementDuration(1, USER_SOURCE), (Stage.TRANSPORT,))), "cycle"),
        (_route(customs=NA), "applicable"),
        (_route(transport=RouteStep(ProcurementDuration(1, USER_SOURCE), (Stage.CUSTOMS, Stage.CUSTOMS))), "twice"),
    ],
)
def test_incoherent_routes_are_rejected(route, message):
    with pytest.raises(ValueError, match=message):
        calculate_package_deadlines(on_site=SITE, route=route, request_offers=NA, award=NA)


@pytest.mark.parametrize("value", [-1, 0.5, True])
def test_duration_is_nonnegative_whole_calendar_days(value):
    with pytest.raises(ValueError, match="nonnegative integer"):
        ProcurementDuration(value, USER_SOURCE)


def test_timing_evidence_must_have_a_real_locator():
    with pytest.raises(ValueError, match="source reference"):
        TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "   ")


@pytest.mark.parametrize("days", [1, 10**100])
def test_award_outside_calendar_is_unknown_without_an_exception(days):
    route = Route({**dict.fromkeys(Stage, NA), Stage.FABRICATION: RouteStep(
        ProcurementDuration(days, USER_SOURCE), (),
    )}, order_evidence=USER_SOURCE)
    result = calculate_package_deadlines(
        on_site=OnSiteDate(date.min, SITE_SOURCE), route=route, request_offers=NA, award=NA,
    )
    assert result.award_by is None and result.request_offers_by is None
    assert result.missing_inputs == ("award_date_out_of_range",)


def test_tender_underflow_keeps_independently_supported_award_and_provenance():
    result = calculate_package_deadlines(
        on_site=OnSiteDate(date.min, SITE_SOURCE), route=Route(dict.fromkeys(Stage, NA), None),
        request_offers=ProcurementDuration(10**100, USER_SOURCE), award=NA,
    )
    assert result.award_by is not None and result.award_by.value == date.min
    assert SITE_SOURCE in result.award_by.sources
    assert result.request_offers_by is None and result.missing_inputs == ("request_offers_date_out_of_range",)
