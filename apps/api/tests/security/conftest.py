"""Shared fixtures for the security suite."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from src.config import settings

API_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def migrated_database_url() -> Iterator[str]:
    """Own database at Alembic head, so RLS checks see the shipped policies.

    ``test_engine`` empties the shared test database when it finishes, and its
    ORM schema has no policies for most tables: a catalog check run there
    either fails or passes over nothing.
    """
    base = make_url(settings.database_url).set(drivername="postgresql")
    admin = base.set(database="postgres").render_as_string(hide_password=False)
    name = f"c2pro_rls_{uuid4().hex[:12]}"
    url = base.set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=API_DIR,
            env={**os.environ, "DATABASE_URL": url, "TEST_DATABASE_URL": url},
            check=True,
            capture_output=True,
            text=True,
        )
        yield url
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
