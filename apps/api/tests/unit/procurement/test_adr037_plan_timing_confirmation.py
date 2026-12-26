from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from src.procurement.domain.plan_timing_confirmation import (
    ActivityEvidenceConflict,
    ApprovedActivity,
    PlanTimingValues,
    TimingRevisionConflict,
    TimingScope,
    confirm_timing,
    edit_timing,
)

SCOPE = TimingScope(UUID(int=1), UUID(int=2), UUID(int=3))
ACTIVITY = ApprovedActivity(
    SCOPE.tenant_id, SCOPE.project_id, UUID(int=4), UUID(int=5), UUID(int=9), UUID(int=10),
    "ACT-03", "P6:23", date(2027, 1, 5),
)
EDITOR = UUID(int=6)
NOW = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)


def _edit(*, previous=None, expected=0, values=PlanTimingValues(delivery_days=0), activity=ACTIVITY):
    return edit_timing(
        scope=SCOPE, previous=previous, expected_version=expected, values=values, approved_activity=activity,
    )


def _confirm(draft, *, expected=1, activity=ACTIVITY, when=NOW):
    return confirm_timing(
        draft, expected_version=expected, current_activity=activity, authorized_editor_id=EDITOR, confirmed_at=when,
    )


def test_edit_then_confirm_keeps_user_date_separate_from_activity_start_and_preserves_history():
    entered = PlanTimingValues(required_on_site=date(2027, 1, 3), delivery_days=12, execution_days=3)
    draft = _edit(values=entered)
    confirmed = _confirm(draft)
    updated = _edit(previous=confirmed, expected=2, values=replace(entered, delivery_days=8))
    assert not draft.confirmed and not updated.confirmed
    assert confirmed.version == 2 and confirmed.confirmed_by == EDITOR
    assert confirmed.confirmed_at == NOW and updated.confirmed_at is None
    assert confirmed.values == entered and confirmed.activity == ACTIVITY
    assert updated.version == 3 and updated.values.delivery_days == 8
    assert confirmed.activity.approved_start == date(2027, 1, 5)
    assert confirmed.activity.approved_start != entered.required_on_site


def test_missing_changed_and_foreign_activity_never_confirm():
    draft = _edit()
    for evidence in (
        None, replace(ACTIVITY, schedule_revision_id=UUID(int=7)), replace(ACTIVITY, locator="P6:24"),
        replace(ACTIVITY, wbs_baseline_id=UUID(int=8)),
    ):
        with pytest.raises(ActivityEvidenceConflict):
            _confirm(draft, activity=evidence)
    with pytest.raises(ActivityEvidenceConflict, match="outside"):
        _edit(activity=replace(ACTIVITY, tenant_id=UUID(int=8)))


def test_stale_revision_wrong_scope_and_confirmed_revision_do_not_create_another_version():
    draft = _edit()
    with pytest.raises(TimingRevisionConflict):
        _edit(previous=draft)
    with pytest.raises(TimingRevisionConflict, match="scope"):
        _edit(previous=replace(draft, scope=replace(SCOPE, package_id=UUID(int=8))), expected=1)
    with pytest.raises(TimingRevisionConflict):
        _confirm(draft, expected=0)
    with pytest.raises(TimingRevisionConflict):
        _confirm(_confirm(draft), expected=2)


def test_zero_duration_can_be_confirmed_but_missing_values_cannot():
    assert _confirm(_edit()).values.delivery_days == 0
    with pytest.raises(ValueError, match="no plan timing values"):
        _confirm(_edit(values=PlanTimingValues()))
    with pytest.raises(ValueError, match="timezone"):
        _confirm(_edit(), when=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="calendar days"):
        PlanTimingValues(execution_days=-1)
