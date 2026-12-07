"""WP3b offline read-only export regressions using synthetic rows."""
import json
import stat
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from scripts import review_eval_run as exporter

pytestmark = pytest.mark.unit


@pytest.fixture
def private_tmp():
    # CI sets pytest's basetemp inside the checkout. Exercise the real
    # outside-repository restriction, not a bypass of production validation.
    with TemporaryDirectory(dir="/tmp") as directory:
        yield Path(directory)


@pytest.fixture
def persisted():
    run = {key: uuid4() for key in ("run_id", "document_id", "document_revision_id", "project_id")}
    run.update(source_sha256="a" * 64, status="COMPLETE")
    snapshot = {
        "schema": "n4_review_diagnostics/v1", "engine": "review_global_v1",
        "run_id": str(run["run_id"]), "source_sha256": run["source_sha256"],
        "profile": '{"packs":[],"jurisdiction":null}', "complete": True,
        "input_tokens": 100, "output_tokens": 30, "settled_cost_usd": "0.001",
        "latency_ms": 20, "open_reservations": 0,
        "diagnostics": {
            "accepted": 1, "rejected": {"SYNTHETIC": 2}, "capped": 0, "capped_to_none": 0,
            "coverage_problem": None, "document_examined_completely": True,
            "control_coverage": [[f"EPC-{n:02}", "CON_RIESGO"] for n in range(1, 21)],
            "outstanding_references": ["Synthetic annex"],
        },
    }
    claim = {
        "title": "Synthetic", "risk_reason": "Synthetic analysis", "epc_control_id": "EPC-02",
        "finding_type": "INCOHERENCIA", "severity_proposed": "HIGH", "cross_check_status": "PARTIAL",
        "verification_citations": [
            {"text": "Synthetic verified clause", "status": "PAGE_CORRECTED",
             "actual_page": 2, "claimed_page": 1, "clause": "4"},
            {"text": "Synthetic unverified clause", "status": "NOT_VERIFIED",
             "actual_page": None, "claimed_page": 3, "clause": "5"},
        ],
    }
    return {"snapshot": snapshot, "run": run, "rows": [{"finding_id": uuid4(), "claim": claim}],
                "spent_usd": Decimal("0.001"), "open_reservations": 0, "experiment_id": uuid4(), "ordinal": 1}


def test_export_preserves_verification_and_diagnostics(persisted, private_tmp):
    payload = exporter.export_payload(**persisted)
    assert payload["schema"] == "review_eval_run/v1"
    assert payload["complete"] is True
    assert payload["input_tokens"] == 100 and payload["output_tokens"] == 30
    assert payload["diagnostics"] == persisted["snapshot"]["diagnostics"]
    finding = payload["findings"][0]
    assert finding["severity"] == "ALTA" and finding["cross_check_status"] == "PARTIAL"
    assert [(c["verified"], c["page"]) for c in finding["citations"]] == [(True, 2), (False, None)]
    root = exporter.private_root(private_tmp)
    path = exporter.write_private(root, payload)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == payload
    with pytest.raises(FileExistsError):
        exporter.write_private(root, payload)


@pytest.mark.parametrize("problem", ["lineage", "ledger", "missing_verification", "false_page", "count"])
def test_export_fails_closed(persisted, problem):
    if problem == "lineage":
        persisted["snapshot"]["run_id"] = str(uuid4())
    elif problem == "ledger":
        persisted["spent_usd"] = Decimal("1")
    elif problem == "missing_verification":
        del persisted["rows"][0]["claim"]["verification_citations"]
    elif problem == "false_page":
        persisted["rows"][0]["claim"]["verification_citations"][1]["actual_page"] = 3
    else:
        persisted["snapshot"]["diagnostics"]["accepted"] = 0
    with pytest.raises(ValueError):
        exporter.export_payload(**persisted)


def _manifest_entry(run, ordinal):
    return {"project_id": str(run["project_id"]), "document_id": str(run["document_id"]),
            "revision_id": str(run["document_revision_id"]), "ordinal": ordinal}


def test_private_manifest_and_duplicate_pairs(private_tmp, persisted):
    root = exporter.private_root(private_tmp)
    manifest = root / "manifest.json"
    run = persisted["run"]
    entry = _manifest_entry(run, 3)
    manifest.write_text(json.dumps([entry]))
    manifest.chmod(0o600)
    assert exporter.read_manifest(manifest, root) == [
        exporter.ExportTarget(run["project_id"], run["document_id"], run["document_revision_id"], 3),
    ]
    manifest.write_text(json.dumps([entry, entry]))
    with pytest.raises(ValueError, match="duplicate"):
        exporter.read_manifest(manifest, root)
    manifest.chmod(0o644)
    with pytest.raises(ValueError, match="private manifest"):
        exporter.read_manifest(manifest, root)


@pytest.mark.parametrize("field", ["project_id", "document_id", "revision_id", "ordinal"])
def test_manifest_rejects_reuse_across_executions(private_tmp, field):
    root = exporter.private_root(private_tmp)
    entries = [_manifest_entry({k: uuid4() for k in ("project_id", "document_id", "document_revision_id")}, n)
               for n in (1, 2, 3)]
    entries[2][field] = entries[0][field]
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(entries))
    manifest.chmod(0o600)
    with pytest.raises(ValueError, match="duplicate"):
        exporter.read_manifest(manifest, root)


@pytest.mark.parametrize("ordinal", [0, 4, True, "2", 2.0])
def test_manifest_rejects_invalid_ordinals(private_tmp, persisted, ordinal):
    root = exporter.private_root(private_tmp)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps([_manifest_entry(persisted["run"], ordinal)]))
    manifest.chmod(0o600)
    with pytest.raises(ValueError, match="invalid"):
        exporter.read_manifest(manifest, root)


@pytest.mark.asyncio
async def test_loader_queries_only_exact_read_scope(persisted):
    run, snapshot = persisted["run"], persisted["snapshot"]
    artifacts = MagicMock()
    artifacts.mappings.return_value.all.return_value = [{**run, "snapshot": snapshot}]
    findings = MagicMock()
    findings.mappings.return_value.all.return_value = persisted["rows"]
    usage = MagicMock()
    usage.mappings.return_value.one.return_value = {"spent": persisted["spent_usd"], "open": 0}
    session = SimpleNamespace(execute=AsyncMock(side_effect=[artifacts, findings, usage]))
    tenant = uuid4()
    result = await exporter.load_export(
        session, tenant_id=tenant, project_id=run["project_id"],
        document_id=run["document_id"], revision_id=run["document_revision_id"],
        experiment_id=persisted["experiment_id"], ordinal=1,
    )
    assert result == exporter.export_payload(**persisted)
    for call in session.execute.call_args_list:
        query, params = call.args
        assert str(query).strip().startswith("SELECT")
        assert params["tenant"] == str(tenant)
        assert params["project"] == str(run["project_id"])
        assert params["document"] == str(run["document_id"])
        assert params["revision"] == str(run["document_revision_id"])


@pytest.mark.asyncio
async def test_multiproject_manifest_runs_real_exporter_readonly(private_tmp, monkeypatch):
    from copy import deepcopy

    root = exporter.private_root(private_tmp)
    experiment, tenant = uuid4(), uuid4()
    source = persisted.__wrapped__()
    data = {}
    manifest_rows = []
    for ordinal in (3, 1, 2):  # input order must not reassign the execution ordinals
        item = deepcopy(source)
        item["run"].update({key: uuid4() for key in ("run_id", "document_id", "document_revision_id", "project_id")})
        item["snapshot"]["run_id"] = str(item["run"]["run_id"])
        item.update(experiment_id=experiment, ordinal=ordinal)
        item["rows"][0]["finding_id"] = uuid4()
        entry = _manifest_entry(item["run"], ordinal)
        manifest_rows.append(entry)
        data[(entry["project_id"], entry["document_id"], entry["revision_id"])] = item
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(manifest_rows))
    manifest.chmod(0o600)

    async def execute(query, params=None):
        sql = str(query).strip()
        result = MagicMock()
        if sql.startswith("SET TRANSACTION READ ONLY"):
            return result
        if sql.startswith("SELECT set_config"):
            assert params == {"tenant": str(tenant)}
            return result
        assert sql.startswith("SELECT")
        assert params["tenant"] == str(tenant)
        item = data[(params["project"], params["document"], params["revision"])]
        if "FROM public.document_artifacts" in sql:
            result.mappings.return_value.all.return_value = [{**item["run"], "snapshot": item["snapshot"]}]
        else:
            assert params["run"] == str(item["run"]["run_id"])
            if "FROM public.n4_candidate_findings" in sql:
                result.mappings.return_value.all.return_value = item["rows"]
            elif "FROM public.n4_usage_reservations" in sql:
                result.mappings.return_value.one.return_value = {"spent": item["spent_usd"], "open": 0}
            else:
                pytest.fail("unexpected SQL")
        return result

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    tx = session.begin.return_value
    tx.__aenter__ = AsyncMock(return_value=tx)
    tx.__aexit__ = AsyncMock(return_value=False)
    session.execute = AsyncMock(side_effect=execute)
    engine = SimpleNamespace(dispose=AsyncMock())
    create_engine = MagicMock(return_value=engine)
    monkeypatch.setattr(exporter, "create_async_engine", create_engine)
    monkeypatch.setattr(exporter, "AsyncSession", lambda _engine: session)
    await exporter.run_export(SimpleNamespace(
        private_root=root, manifest=manifest, tenant_id=tenant, experiment_id=experiment,
    ))
    results = [json.loads(path.read_text()) for path in root.glob("*.json") if path != manifest]
    assert len(results) == 3 and {row["ordinal"] for row in results} == {1, 2, 3}
    assert len({row["project_id"] for row in results}) == 3
    assert len({row["revision_id"] for row in results}) == 3
    assert len({row["run_id"] for row in results}) == 3
    assert {row["experiment_id"] for row in results} == {str(experiment)}
    for row in results:
        item = data[(row["project_id"], row["document_id"], row["revision_id"])]
        assert row == exporter.export_payload(**item)
        assert stat.S_IMODE((root / (row["run_id"] + ".json")).stat().st_mode) == 0o600
    assert create_engine.call_args.kwargs["isolation_level"] == "REPEATABLE READ"
    assert create_engine.call_args.kwargs["hide_parameters"] is True
    assert str(session.execute.call_args_list[0].args[0]) == "SET TRANSACTION READ ONLY"
    assert session.execute.await_count == 11
    engine.dispose.assert_awaited_once()
