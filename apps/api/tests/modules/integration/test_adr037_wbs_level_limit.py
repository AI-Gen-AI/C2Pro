"""The ADR-037 depth policy wraps the existing human WBS approval API."""

from __future__ import annotations

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import src.temporal.application.project_snapshot_trigger as snapshot_trigger
from src.projects.adapters.persistence.models import ProjectORM
from src.wbs.adapters.persistence.models import WBSNodeORM
from src.wbs.intelligence.profiles.catalog import default_catalog
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import Scope, _scope
from tests.modules.integration.test_pc2a2_wbs_governed_api import _call, _command

pytestmark = pytest.mark.asyncio


async def _draft_chain(db, s, names, profile):
    created = await _call(
        db,
        s,
        s.author,
        "POST",
        "/change-sets",
        {
            "title": "Synthetic WBS",
            "profile_refs": [default_catalog().get(profile, "1.0.0").pin()],
        },
    )
    assert created.status_code == 201, created.text
    change_set, revision = created.json()["id"], created.json()["revision"]
    parent_id = None
    for level, name in enumerate(names, 1):
        result = await _command(
            db,
            s,
            change_set,
            revision,
            {
                "type": "ADD_NODE",
                "parent_id": parent_id,
                "node": {
                    "name": name,
                    "code": f"WORK-{level}",
                    "control_level": "work_package" if level == len(names) else "none",
                },
            },
        )
        assert result.status_code == 200, result.text
        parent_id = result.json()["node_ids"][0]
        revision = result.json()["revision"]
    return change_set, revision


@pytest.mark.parametrize(
    ("project_type", "profile", "names"),
    [
        (
            "epc",
            "solar_pv",
            ("Solar project", "Civil", "Foundations", "North area", "Pour test plinth"),
        ),
        (
            "other",
            "software",
            ("Software product", "Delivery", "Platform", "Access", "Publish test endpoint"),
        ),
    ],
)
async def test_five_levels_require_project_opt_in_without_promoting_draft(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    project_type,
    profile,
    names,
) -> None:
    monkeypatch.setattr(snapshot_trigger, "enqueue_project_snapshot", lambda **kwargs: None)
    scope = await _scope(db)
    await db.execute(
        update(ProjectORM).where(ProjectORM.id == scope.project).values(project_type=project_type)
    )
    await db.commit()
    assert (await _call(db, scope, scope.author, "GET", "/level-limit")).json() == {"max_levels": 4}
    change_set, revision = await _draft_chain(db, scope, names, profile)
    path = f"/change-sets/{change_set}"

    rejected = await _call(
        db, scope, scope.author, "POST", f"{path}/submit", {"expected_revision": revision}
    )
    assert rejected.status_code == 422
    assert "at most 4 WBS levels" in rejected.json()["details"]["violations"][0]
    assert (await _call(db, scope, scope.author, "GET", path)).json()["status"] == "DRAFT"
    assert (await _call(db, scope, scope.author, "GET", "/authority")).json()["approved"] is False

    raised = await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 5})
    assert raised.status_code == 200 and raised.json() == {"max_levels": 5}
    submitted = await _call(
        db, scope, scope.author, "POST", f"{path}/submit", {"expected_revision": revision}
    )
    assert submitted.status_code == 200, submitted.text
    payload = {
        "expected_revision": revision,
        "expected_digest": submitted.json()["submitted_digest"],
    }

    # A setting change after submit cannot slip an out-of-policy baseline through approval.
    assert (
        await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 4})
    ).status_code == 200
    refused = await _call(db, scope, scope.admin, "POST", f"{path}/approve", payload)
    assert refused.status_code == 422
    assert (await _call(db, scope, scope.author, "GET", path)).json()["status"] == "SUBMITTED"
    assert (await _call(db, scope, scope.author, "GET", "/authority")).json()["approved"] is False

    assert (
        await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 5})
    ).status_code == 200
    approved = await _call(db, scope, scope.admin, "POST", f"{path}/approve", payload)
    assert approved.status_code == 200, approved.text
    assert approved.json()["change_set_digest"] == payload["expected_digest"]
    live = (
        (
            await db.execute(
                select(WBSNodeORM)
                .where(WBSNodeORM.project_id == scope.project)
                .order_by(WBSNodeORM.depth)
            )
        )
        .scalars()
        .all()
    )
    assert [(row.depth, row.name) for row in live] == list(enumerate(names))
    reduced = await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 4})
    assert (
        reduced.status_code == 409
        and reduced.json()["error_code"] == "WBS_LIMIT_BELOW_APPROVED_DEPTH"
    )
    assert (await _call(db, scope, scope.author, "GET", "/level-limit")).json() == {"max_levels": 5}


async def test_level_setting_is_admin_only_tenant_scoped_and_strict(db: AsyncSession) -> None:
    scope, other = await _scope(db), await _scope(db)
    for value in (0, 6, True, "5", 4.5, None):
        invalid = await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": value})
        assert invalid.status_code == 422
    denied = await _call(db, scope, scope.author, "PUT", "/level-limit", {"max_levels": 5})
    assert denied.status_code == 403
    foreign = Scope(other.tenant, scope.project, other.author, other.admin, other.admin2)
    assert (await _call(db, foreign, other.admin, "GET", "/level-limit")).status_code == 404
    assert (
        await _call(db, foreign, other.admin, "PUT", "/level-limit", {"max_levels": 5})
    ).status_code == 404
    assert (
        await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 1})
    ).status_code == 200
    assert (await _call(db, other, other.admin, "GET", "/level-limit")).json() == {"max_levels": 4}


async def test_project_opt_in_is_not_permission_to_approve_six_levels(db: AsyncSession) -> None:
    scope = await _scope(db)
    assert (
        await _call(db, scope, scope.admin, "PUT", "/level-limit", {"max_levels": 5})
    ).status_code == 200
    change_set, revision = await _draft_chain(
        db, scope, tuple(f"Part {i}" for i in range(6)), "software"
    )
    rejected = await _call(
        db,
        scope,
        scope.author,
        "POST",
        f"/change-sets/{change_set}/submit",
        {
            "expected_revision": revision,
        },
    )
    assert rejected.status_code == 422
    assert "at most 5 WBS levels" in rejected.json()["details"]["violations"][0]
