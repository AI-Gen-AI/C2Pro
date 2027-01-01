from pathlib import Path
from runpy import run_path


def test_procurement_multi_wbs_sql_is_exact_alembic_mirror():
    root = Path(__file__).resolve().parents[5]
    module = run_path(
        str(root / "apps/api/alembic/versions/20261230_0001_procurement_package_wbs_nodes.py")
    )
    mirror = root / "supabase/migrations" / module["SUPABASE_MIRROR"]
    assert mirror.read_text() == module["supabase_sql"]()


def _statements() -> list[str]:
    root = Path(__file__).resolve().parents[5]
    module = run_path(
        str(root / "apps/api/alembic/versions/20261230_0001_procurement_package_wbs_nodes.py")
    )
    return list(module["UPGRADE_STATEMENTS"])


def test_the_primary_link_backfill_runs_before_row_level_security_is_forced():
    statements = _statements()
    backfill = next(
        index
        for index, statement in enumerate(statements)
        if "INSERT INTO public.procurement_package_wbs_nodes" in statement
    )
    forced = next(
        index for index, statement in enumerate(statements) if "FORCE ROW LEVEL SECURITY" in statement
    )
    assert backfill < forced, "the backfill must run as the owner, before FORCE RLS hides the rows"


def test_only_extra_links_are_checked_when_a_baseline_is_inserted():
    trigger = next(statement for statement in _statements() if "require_extra_wbs_links() RETURNS" in statement)
    assert "AND l.position > 1" in trigger, "the mandatory link is covered by trg_procurement_baseline_require_links"


def test_extra_links_are_validated_against_the_newest_approved_baseline():
    validate = next(
        statement for statement in _statements() if "procurement_package_wbs_node_validate() RETURNS" in statement
    )
    assert "IF NEW.position > 1 THEN" in validate
    assert "ORDER BY b.baseline_no DESC LIMIT 1" in validate
    assert "package_baseline := approved_baseline;" in validate
