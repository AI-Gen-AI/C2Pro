"""WP3b offline read-only export regressions using synthetic rows."""
import json
import stat
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from scripts import review_eval_run as exporter

pytestmark = pytest.mark.unit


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


def test_export_preserves_verification_and_diagnostics(persisted, tmp_path):
    payload = exporter.export_payload(**persisted)
    assert payload["schema"] == "review_eval_run/v1"
    assert payload["complete"] is True
    assert payload["input_tokens"] == 100 and payload["output_tokens"] == 30
    assert payload["diagnostics"] == persisted["snapshot"]["diagnostics"]
    finding = payload["findings"][0]
    assert finding["severity"] == "ALTA" and finding["cross_check_status"] == "PARTIAL"
    assert [(c["verified"], c["page"]) for c in finding["citations"]] == [(True, 2), (False, None)]
    tmp_path.chmod(0o700)
    root = exporter.private_root(tmp_path)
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


def test_private_manifest_and_duplicate_pairs(tmp_path, persisted):
    tmp_path.chmod(0o700)
    root = exporter.private_root(tmp_path)
    manifest = root / "manifest.json"
    run = persisted["run"]
    pair = [str(run["document_id"]), str(run["document_revision_id"])]
    manifest.write_text(json.dumps([pair]))
    manifest.chmod(0o600)
    assert exporter.read_manifest(manifest, root) == [(run["document_id"], run["document_revision_id"])]
    manifest.write_text(json.dumps([pair, pair]))
    with pytest.raises(ValueError, match="duplicate"):
        exporter.read_manifest(manifest, root)
    manifest.chmod(0o644)
    with pytest.raises(ValueError, match="private manifest"):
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
