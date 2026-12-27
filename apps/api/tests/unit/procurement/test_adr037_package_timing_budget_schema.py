"""C2 (a-b): timing, route steps and approved budget lines stay one schema contract."""

import ast
import re
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[5]
MIGRATION = "20261228_0001_procurement_package_timing_and_budget.py"


def _source() -> str:
    return (ROOT / "apps/api/alembic/versions" / MIGRATION).read_text()


def _graph() -> tuple[dict[str, str], dict[str, list[str]]]:
    revisions: dict[str, str] = {}
    parents: dict[str, list[str]] = {}
    for path in (ROOT / "apps/api/alembic/versions").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        match = re.search(r"^revision\s*(?::[^=]+)?=\s*(['\"])(.+?)\1", text, re.MULTILINE)
        if match is None:
            continue
        revision = match.group(2)
        revisions[revision] = path.name
        down = re.search(r"^down_revision\s*(?::[^=]+)?=\s*(.+)$", text, re.MULTILINE)
        if down is None:
            parents[revision] = []
            continue
        parsed = ast.literal_eval(down.group(1).strip())
        parents[revision] = [] if parsed is None else ([parsed] if isinstance(parsed, str) else list(parsed))
    return revisions, parents


def test_supabase_mirror_is_exact():
    migration = run_path(str(ROOT / "apps/api/alembic/versions" / MIGRATION))
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration["supabase_sql"]()


def test_migration_chains_to_the_previous_head_and_keeps_a_single_head():
    revisions, parents = _graph()
    assert revisions["20261228_0001"] == MIGRATION
    assert parents["20261228_0001"] == ["20261227_0001"]
    referenced = {parent for items in parents.values() for parent in items if parent}
    assert {revision for revision in revisions if revision not in referenced} == {"20261228_0001"}


def test_route_steps_follow_the_merged_stage_model():
    source = _source()
    assert "CREATE TABLE public.procurement_package_route_steps" in source
    assert "CHECK (stage IN ('fabrication','transport','inspection_or_fat','customs'))" in source
    assert "'approved_source','user_confirmed','supplier_confirmed','c2pro_estimate'" in source
    assert "cardinality(predecessors) BETWEEN 0 AND 4" in source
    assert "UNIQUE (tenant_id, project_id, package_id, stage)" in source


def test_package_keeps_no_flat_day_columns():
    source = _source()
    for column in ("production_days", "transit_days", "purchase_cycle_days", "delivery_days", "execution_days"):
        assert column not in source


def test_route_order_evidence_is_optional_but_complete():
    source = _source()
    assert "route_order_evidence_origin text" in source and "route_order_evidence_ref text" in source
    assert "ck_procurement_package_route_order_evidence" in source


def test_budget_lines_link_to_the_contracted_revision_lines():
    source = _source()
    assert "REFERENCES public.budget_forecast_lines (tenant_id, project_id, role, item_code)" in source
    assert "role text NOT NULL DEFAULT 'contracted' CHECK (role = 'contracted')" in source
    assert "ON DELETE CASCADE" in source and "ON DELETE RESTRICT" in source
    assert "FORCE ROW LEVEL SECURITY" in source

def test_downgrade_guard_covers_every_new_package_column():
    guard = _source().split("def downgrade", 1)[1].split("DROP TABLE", 1)[0]
    for column in ("required_on_site", "amount", "timing_confirmed_at", "route_order_evidence_origin"):
        assert f"{column} IS NOT NULL" in guard
