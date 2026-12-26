from pathlib import Path
from runpy import run_path

import yaml

from src.main import create_application

ROOT = Path(__file__).resolve().parents[5]


def test_procurement_components_supabase_mirror_is_exact():
    migration = run_path(str(ROOT / "apps/api/alembic/versions/20261223_0003_procurement_components.py"))
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration["supabase_sql"]()


def test_procurement_status_supabase_mirror_is_exact():
    migration = run_path(str(ROOT / "apps/api/alembic/versions/20261223_0004_procurement_status_history.py"))
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration["supabase_sql"]()


def test_operational_procurement_contract_matches_checked_in_schema():
    live = create_application().openapi()
    doc = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text())
    codegen = yaml.safe_load((ROOT / "apps/web/schema/api.json").read_text())
    paths = {path: ops for path, ops in live["paths"].items() if "/procurement-plan" in path}
    assert len(paths) == 4
    for stored in (doc, codegen):
        assert {path: stored["paths"][path] for path in paths} == paths
        for name, schema in live["components"]["schemas"].items():
            if "Procurement" in name or name in {"PackageSourcingStrategy", "PackageStatus"}:
                assert stored["components"]["schemas"][name] == schema
