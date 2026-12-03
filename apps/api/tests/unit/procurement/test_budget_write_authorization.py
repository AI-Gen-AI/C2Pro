"""Budget mutations use the existing editable-role contract."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.procurement.adapters.http.router import _require_budget_write


def test_budget_write_rejects_viewer_role():
    with pytest.raises(HTTPException) as exc_info:
        _require_budget_write(SimpleNamespace(can_edit=False))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Budget write access requires an editor role"


def test_budget_write_allows_existing_editable_role():
    _require_budget_write(SimpleNamespace(can_edit=True, id=uuid4()))
