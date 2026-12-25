from pathlib import Path
from runpy import run_path


def test_procurement_wbs_sql_is_exact_alembic_mirror():
    root = Path(__file__).resolve().parents[5]
    m = run_path(str(root / "apps/api/alembic/versions/20261223_0002_procurement_wbs_links.py"))
    assert (root / "supabase/migrations" / m["SUPABASE_MIRROR"]).read_text() == m["supabase_sql"]()
