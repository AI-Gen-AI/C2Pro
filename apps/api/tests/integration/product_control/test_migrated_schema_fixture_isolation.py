"""Prove that the mutable pytest fixture cannot reset the migrated integrity DB."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

_REQUIRED = os.environ.get("C2PRO_REQUIRE_MIGRATED_TEST_DSN") == "1"
_DSN = os.environ.get("C2PRO_MIGRATED_TEST_DSN")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _REQUIRED, reason="migration integrity lane only"),
]


async def test_mutable_fixture_is_not_the_migrated_database(db: AsyncSession) -> None:
    assert _DSN, "the migration integrity lane requires a dedicated migrated database"
    scratch = os.environ.get("C2PRO_MIGRATION_SCRATCH_DSN")
    assert scratch, "the migration integrity lane requires a separate migration scratch database"
    mutable = await db.scalar(text("SELECT current_database()"))
    assert await db.scalar(text("SELECT to_regclass('public.alembic_version')")) is None
    migrated_url = make_url(_DSN)
    assert len({mutable, migrated_url.database, make_url(scratch).database}) == 3

    engine = create_async_engine(migrated_url.set(drivername="postgresql+asyncpg"))
    try:
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT current_database()")) == migrated_url.database
            assert (
                await conn.execute(text("SELECT version_num FROM public.alembic_version"))
            ).scalar_one()
            assert await conn.scalar(text("SELECT to_regclass('public.projects')")) is not None
    finally:
        await engine.dispose()
