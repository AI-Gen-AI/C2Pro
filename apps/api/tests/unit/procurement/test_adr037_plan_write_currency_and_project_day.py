"""La escritura exige moneda y el plan cuenta el día del proyecto, no el de Greenwich."""

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from src.procurement.adapters.http.package_plan_router import (
    SetPackageAmount,
    _project_today,
    _shared_currency,
)
from src.procurement.domain.package_cost_summary import PackageCosts


def test_set_package_amount_requires_a_currency():
    with pytest.raises(ValidationError):
        SetPackageAmount(amount="100.00")
    assert SetPackageAmount(amount="100.00", currency="EUR").currency == "EUR"


def test_project_day_is_the_local_one():
    # 23:30 UTC del 30 es la 00:30 del 31 en Madrid: el plan no puede ir un día por detrás.
    assert _project_today(datetime(2026, 12, 30, 23, 30, tzinfo=UTC)) == date(2026, 12, 31)
    # Y a media mañana coinciden.
    assert _project_today(datetime(2026, 12, 30, 10, 0, tzinfo=UTC)) == date(2026, 12, 30)


def test_a_node_keeps_no_currency_when_its_packages_mix_or_lack_one():
    assert _shared_currency([("EUR", PackageCosts()), ("EUR", PackageCosts())]) == "EUR"
    assert _shared_currency([("EUR", PackageCosts()), ("USD", PackageCosts())]) is None
    assert _shared_currency([(None, PackageCosts())]) is None
