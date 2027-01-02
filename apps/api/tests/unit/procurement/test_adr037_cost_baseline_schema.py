"""C2 (2b): the approved cost baseline hangs from contracted parts by an explicit parent."""

import ast
import re
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[5]
MIGRATION = "20261229_0001_procurement_cost_baseline.py"
PREVIOUS_HEAD = "20261228_0001"


def _source() -> str:
    return (ROOT / "apps/api/alembic/versions" / MIGRATION).read_text(encoding="utf-8")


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
    assert parents["20261229_0001"] == [PREVIOUS_HEAD]
    referenced = {parent for values in parents.values() for parent in values}
    heads = sorted(revision for revision in revisions if revision not in referenced)
    # La cabeza la mueven cada migración nueva que se apoya en la cadena de D5; la última,
    # el directorio de clientes del barrido N4 (20270101_0003), que cuelga de la provisión
    # mensual de topes N4 (20270101_0002) y esta de la marca de proyecto sintético
    # (ADR-038, 20270101_0001).
    assert heads == ["20270101_0003"]
    assert parents["20270101_0003"] == ["20270101_0002"]
    assert parents["20270101_0002"] == ["20270101_0001"]
    assert parents["20270101_0001"] == ["20261230_0004"]


def test_the_approved_cost_baseline_role_is_the_new_one_and_forecast_is_never_used():
    source = _source()
    assert "role IN ('contracted', 'forecast', 'cost_baseline')" in source
    assert "role IN ('contracted', 'cost_baseline')" in source
    # El rol `forecast` mezcla el coste del parser con la previsión actualizada: no entra.
    assert "role IN ('contracted', 'cost_baseline', 'forecast')" not in source


def test_a_cost_line_hangs_from_a_contracted_part_inside_the_same_package():
    source = _source()
    assert "FOREIGN KEY (tenant_id, project_id, package_id, parent_budget_line_id)" in source
    assert "REFERENCES public.procurement_package_budget_lines (tenant_id, project_id, package_id, id)" in source
    assert "ON DELETE RESTRICT" in source
    assert "ADD COLUMN parent_budget_line_id uuid" in source


def test_only_a_cost_line_can_hang_and_never_from_itself():
    source = _source()
    assert "(role = 'contracted' AND parent_budget_line_id IS NULL) OR role = 'cost_baseline'" in source
    assert "parent_budget_line_id <> id" in source


def test_downgrade_refuses_to_drop_a_linked_cost_baseline():
    source = _source()
    assert "Cannot downgrade after approved cost baseline lines are linked" in source
    assert "CHECK (role = 'contracted')" in source
