"""D5 schema and checked-in Supabase SQL must carry the same policy."""

from pathlib import Path
from runpy import run_path


def test_supabase_mirror_matches_alembic() -> None:
    root = Path(__file__).resolve().parents[5]
    migration = run_path(
        str(root / "apps/api/alembic/versions/20261225_0001_role_contract_source.py")
    )
    assert (root / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration[
        "supabase_sql"
    ]()
