"""Keep the Supabase mirror identical to the Alembic WBS level policy."""

import importlib.util
from pathlib import Path

from src.projects.adapters.persistence.models import ProjectORM


def test_mirror_and_project_column() -> None:
    root = Path(__file__).resolve().parents[5]
    migration = root / "apps/api/alembic/versions/20261223_0001_wbs_level_limit.py"
    spec = importlib.util.spec_from_file_location(migration.stem, migration)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (
        root / "supabase/migrations" / module.SUPABASE_MIRROR
    ).read_text() == module.supabase_sql()
    column = ProjectORM.__table__.c.wbs_max_levels
    assert not column.nullable and column.server_default.arg == "4"
    assert any(c.name == "ck_projects_wbs_max_levels" for c in ProjectORM.__table__.constraints)
