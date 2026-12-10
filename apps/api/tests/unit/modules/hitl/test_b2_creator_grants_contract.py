"""B2 migration and the operator-only historical backfill contract."""
from __future__ import annotations

import json
import sys
from importlib import util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts import backfill_creator_review_grants as script

API = Path(__file__).resolve().parents[4]
MIGRATION = API / "alembic/versions/20261208_0001_b2_creator_review_grants.py"
APPROVAL = "https://github.com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-1"


def test_b2_migration_mirror_and_single_successor(monkeypatch):
    # This static test needs only the SQL statements, like the existing S5
    # contract test. Keep it independent of the installed Alembic CLI.
    monkeypatch.setitem(sys.modules, "alembic", SimpleNamespace(op=SimpleNamespace(execute=lambda *_: None)))
    spec = util.spec_from_file_location("b2_migration_contract", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "20261202_0001"
    assert module.revision == "20261208_0001"
    assert [p.name for p in MIGRATION.parent.glob("*.py")
            if f'down_revision = "{module.down_revision}"' in p.read_text()] == [MIGRATION.name]
    mirror = API.parents[1] / "supabase/migrations" / module.SUPABASE_MIRROR
    assert mirror.read_text() == module.supabase_sql()
    ddl = module.supabase_sql()
    assert "FORCE ROW LEVEL SECURITY" in ddl
    assert "system:project-creator" in ddl
    assert "creator_default" in ddl
    assert "REVOKE ALL ON FUNCTION public.project_review_creator_backfill" in ddl
    assert "GRANT ALL" not in ddl
    assert "UPDATE public.tenants" not in ddl
    assert "Cannot downgrade B2 with creator grant history" in module.DOWNGRADE_STATEMENTS[0]


@pytest.fixture
def manifest():
    # The project's pytest addopts place tmp_path inside the checkout.
    # A valid private manifest must live outside it, even in dry-run.
    with TemporaryDirectory(prefix="c2pro-b2-private-", dir=script.REPO.parent) as directory:
        path = Path(directory) / "manifest.json"
        payload = {"environment": "pilot", "entries": [{
            "tenant_id": str(uuid4()), "project_id": str(uuid4()), "creator_user_id": str(uuid4()),
            "approval_reference": APPROVAL, "evidence_reference": "synthetic:creator-evidence",
        }]}
        path.write_text(json.dumps(payload))
        path.chmod(0o600)
        assert not path.resolve().is_relative_to(script.REPO)
        yield path, payload


def test_dry_run_default_has_no_database_connection(manifest, monkeypatch, capsys):
    path, _ = manifest

    attempts = []

    def unexpected(*args, **kwargs):
        attempts.append("database connection attempted")
        raise AssertionError("database connection attempted")

    monkeypatch.setattr(script, "create_async_engine", unexpected)
    monkeypatch.delenv("C2PRO_B2_PILOT_DATABASE_URL", raising=False)
    assert script.main(["--manifest", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "mode": "dry-run", "project_pairs": 1, "database_connected": False, "written": 0,
    }

    # Even a configured target cannot make either dry-run mode connect.
    monkeypatch.setenv("C2PRO_B2_PILOT_DATABASE_URL", "postgresql+asyncpg://example.invalid/pilot")
    monkeypatch.setenv("C2PRO_B2_BACKFILL_TARGET", "pilot")
    for mode in ([], ["--dry-run"]):
        assert script.main(["--manifest", str(path), *mode]) == 0
        assert json.loads(capsys.readouterr().out) == {
            "mode": "dry-run", "project_pairs": 1, "database_connected": False, "written": 0,
        }
    assert script.main(["--manifest", str(path), "--apply"]) == 3
    assert attempts == []


def test_private_manifest_inside_checkout_is_refused_before_any_connection(manifest, monkeypatch):
    _, payload = manifest
    attempts = []

    def unexpected(*args, **kwargs):
        attempts.append("database connection attempted")
        raise AssertionError("database connection attempted")

    monkeypatch.setattr(script, "create_async_engine", unexpected)
    monkeypatch.setenv("C2PRO_B2_PILOT_DATABASE_URL", "postgresql+asyncpg://example.invalid/pilot")
    monkeypatch.setenv("C2PRO_B2_BACKFILL_TARGET", "pilot")
    with TemporaryDirectory(prefix=".b2-synthetic-manifest-", dir=API) as directory:
        path = Path(directory) / "manifest.json"
        path.write_text(json.dumps(payload))
        path.chmod(0o600)
        assert path.resolve().is_relative_to(script.REPO)
        with pytest.raises(script.BackfillRefused, match="PRIVATE_MANIFEST_REQUIRED"):
            script.load_manifest(path)
        assert script.main(["--manifest", str(path)]) == 3
        assert script.main(["--manifest", str(path), "--dry-run"]) == 3
        assert script.main([
            "--manifest", str(path), "--apply", "--confirm-authorized-pilot",
            "--approval-reference", APPROVAL,
        ]) == 3
    assert attempts == []


@pytest.mark.parametrize("kind", ["wrong_environment", "wrong_approval", "missing_evidence", "duplicate", "public_file"])
def test_manifest_refuses_incomplete_or_unapproved_inputs(manifest, kind):
    path, payload = manifest
    if kind == "wrong_environment":
        payload["environment"] = "production"
    elif kind == "wrong_approval":
        payload["entries"][0]["approval_reference"] = "unverified"
    elif kind == "missing_evidence":
        payload["entries"][0]["evidence_reference"] = ""
    elif kind == "duplicate":
        payload["entries"].append(payload["entries"][0])
    elif kind == "public_file":
        path.chmod(0o644)
    path.write_text(json.dumps(payload))
    with pytest.raises(script.BackfillRefused):
        script.load_manifest(path)
