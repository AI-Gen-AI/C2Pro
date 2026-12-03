"""Budget mutations use the existing editable-role contract."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core.auth.models import User, UserRole
from src.procurement.adapters.http.router import _require_budget_write


def _user(role: UserRole, *, is_active: bool = True) -> User:
    return User(
        tenant_id=uuid4(),
        email=f"{role.value}-{uuid4()}@example.test",
        role=role,
        is_active=is_active,
    )


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
def test_budget_write_rejects_non_editable_roles(role: UserRole):
    with pytest.raises(HTTPException) as exc_info:
        _require_budget_write(_user(role))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Budget write access requires an editor role"


def test_budget_write_rejects_inactive_editor():
    with pytest.raises(HTTPException) as exc_info:
        _require_budget_write(_user(UserRole.USER, is_active=False))

    assert exc_info.value.status_code == 403


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
def test_budget_write_allows_existing_editable_active_role(role: UserRole):
    _require_budget_write(_user(role))
