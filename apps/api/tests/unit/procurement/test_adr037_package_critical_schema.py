"""C4: la criticidad del paquete es un dato guardado y aditivo, nunca derivado."""

import ast
import re
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[5]
MIGRATION = "20261230_0003_procurement_package_critical.py"
# Se recolgará cuando entren las otras migraciones del 30/12, en el orden de fusión.
PREVIOUS_HEAD = "20261230_0002"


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


def test_migration_chains_to_the_live_head_and_keeps_a_single_head():
    revisions, parents = _graph()
    assert parents["20261230_0003"] == [PREVIOUS_HEAD]
    referenced = {parent for values in parents.values() for parent in values}
    heads = sorted(revision for revision in revisions if revision not in referenced)
    # La cabeza la mueve cada migración nueva; la última, el directorio de clientes del
    # barrido N4 (20270101_0003), que cuelga de la provisión mensual de topes N4
    # (20270101_0002) y esta de la marca de proyecto sintético (20270101_0001).
    assert heads == ["20270101_0003"]
    assert parents["20270101_0003"] == ["20270101_0002"]
    assert parents["20270101_0002"] == ["20270101_0001"]


def test_the_flag_is_additive_and_never_null():
    source = (ROOT / "apps/api/alembic/versions" / MIGRATION).read_text(encoding="utf-8")
    assert "ADD COLUMN critical boolean NOT NULL DEFAULT false" in source
    # Aditiva: no se reescribe la tabla ni se toca ninguna columna existente.
    assert "DROP COLUMN" not in source.split("def downgrade")[0]
