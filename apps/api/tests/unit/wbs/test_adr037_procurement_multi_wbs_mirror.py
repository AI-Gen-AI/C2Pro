from pathlib import Path
from runpy import run_path


def test_procurement_multi_wbs_sql_is_exact_alembic_mirror():
    root = Path(__file__).resolve().parents[5]
    module = run_path(
        str(root / "apps/api/alembic/versions/20261230_0001_procurement_package_wbs_nodes.py")
    )
    mirror = root / "supabase/migrations" / module["SUPABASE_MIRROR"]
    assert mirror.read_text() == module["supabase_sql"]()
