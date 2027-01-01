"""ADR-037 level policy on the real migrated project table and its tenant RLS."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.product_control.test_adr025_canonical_wbs_migrated_schema import (
    DSN,
    _project,
    session,  # noqa: F401 - reuse the isolated migrated-schema fixture
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="requires C2PRO_MIGRATED_TEST_DSN"),
]


async def test_migrated_limit_default_constraint_and_existing_project_rls(
    session: AsyncSession,
) -> None:
    tenant, project = await _project(session)
    _, foreign = await _project(session)
    select_levels = text("SELECT wbs_max_levels FROM public.projects WHERE id = :id")
    assert await session.scalar(select_levels, {"id": project}) == 4
    for invalid in (0, 6):
        with pytest.raises(IntegrityError, match="ck_projects_wbs_max_levels"):
            async with session.begin_nested():
                await session.execute(
                    text("UPDATE public.projects SET wbs_max_levels = :value WHERE id = :id"),
                    {"id": project, "value": invalid},
                )

    # Rollback also removes the disposable role and its grants. The role is not the table owner.
    await session.execute(text("CREATE ROLE c2pro_wbs_levels_test NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    await session.execute(text("GRANT SELECT, UPDATE ON public.projects TO c2pro_wbs_levels_test"))
    await session.execute(text("SET LOCAL ROLE c2pro_wbs_levels_test"))
    await session.execute(text("SELECT set_config('app.current_tenant', '', true)"))
    assert await session.scalar(select_levels, {"id": project}) is None
    await session.execute(
        text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant)}
    )
    assert await session.scalar(select_levels, {"id": project}) == 4
    assert await session.scalar(select_levels, {"id": foreign}) is None
    modify = text(
        "UPDATE public.projects SET wbs_max_levels = 5 WHERE id = :id RETURNING wbs_max_levels"
    )
    assert await session.scalar(modify, {"id": foreign}) is None
    assert await session.scalar(modify, {"id": project}) == 5
