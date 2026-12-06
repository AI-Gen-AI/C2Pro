import json
from decimal import Decimal
from pathlib import Path

import pytest
from evals.review_engine.budget import BudgetDecision, budget_decision, require_budget
from evals.review_engine.json_input import CONTROL_IDS, read_run
from evals.review_engine.runner import score_json_runs
from evals.review_engine.scoring import Control

pytestmark = pytest.mark.unit


def payload(n=1):
    return {
        "schema": "review_eval_run/v1",
        "engine": "review_global_v1",
        "experiment_id": "experiment",
        "document_id": f"document-{n}",
        "project_id": f"project-{n}",
        "revision_id": f"revision-{n}",
        "run_id": f"run-{n}",
        "profile": "epc",
        "ordinal": n,
        "complete": True,
        "settled_cost_usd": "0.5",
        "latency_ms": 1500,
        "open_reservations": 0,
        "diagnostics": {
            "control_coverage": [[key, "CONFORME"] for key in sorted(CONTROL_IDS)],
            "document_examined_completely": True,
            "coverage_problem": None,
            "rejected": {"invalid": 2},
            "capped": 1,
            "capped_to_none": 1,
        },
        "findings": [],
    }


def save(root: Path, data: dict, name: str = "run.json") -> Path:
    root.chmod(0o700)
    path = root / name
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)
    return path


def oracle():
    return tuple(Control(key, True, False) for key in sorted(CONTROL_IDS))


def test_presence_from_coverage_even_without_findings(tmp_path):
    p = payload()
    p["diagnostics"]["control_coverage"][0][1] = "AUSENTE"
    p["diagnostics"]["control_coverage"][1][1] = "NO_APLICA"
    p["diagnostics"]["control_coverage"][2][1] = "EN_DOCUMENTO_NO_APORTADO"
    report = score_json_runs((save(tmp_path, p),), tmp_path, oracle(), "controls", 1)
    row = report.runs[0]
    assert row["presence_correct"] == 17
    assert row["presence_unknown"] == 2
    assert row["rejected"] == 2 and row["capped"] == 2
    assert report.state == "COMPLETE"


def test_incomplete_coverage_no_worst(tmp_path):
    p = payload()
    p["diagnostics"]["control_coverage"].pop()
    report = score_json_runs((save(tmp_path, p),), tmp_path, oracle(), "controls", 1)
    assert report.state == "INCOMPLETE" and report.worst is None
    assert report.runs[0]["presence_unknown"] == 1


def test_repeated_run_rejected(tmp_path):
    p = payload()
    a = save(tmp_path, p, "a.json")
    p["ordinal"] = 2
    b = save(tmp_path, p, "b.json")
    with pytest.raises(ValueError, match="duplicate run"):
        score_json_runs((a, b), tmp_path, oracle(), "controls", 3)


def test_worst_of_three(tmp_path):
    paths = []
    for n in range(1, 4):
        p = payload(n)
        if n == 2:
            p["diagnostics"]["control_coverage"][0][1] = "AUSENTE"
        paths.append(save(tmp_path, p, f"r{n}.json"))
    report = score_json_runs(tuple(paths), tmp_path, oracle(), "controls")
    assert report.state == "COMPLETE"
    assert report.worst["presence_correct"]["value"] == 19
    assert report.worst["presence_correct"]["run"] == 2


def test_duplicate_coverage_rejected(tmp_path):
    p = payload()
    p["diagnostics"]["control_coverage"].append(p["diagnostics"]["control_coverage"][0])
    with pytest.raises(ValueError, match="invalid private"):
        read_run(save(tmp_path, p), tmp_path)


@pytest.mark.parametrize(
    ("spent", "estimate", "allowed"),
    [
        ("11.99", "0", True),
        ("11.99", "0.01", False),
        ("14.99", "0.01", False),
        ("14.99", "0.02", False),
    ],
)
def test_shared_budget_guard(spent, estimate, allowed):
    a, b = Decimal(spent), Decimal(estimate)
    assert (budget_decision(a, b) == BudgetDecision.ALLOW) == allowed
    if allowed:
        require_budget(a, b)
    else:
        with pytest.raises(ValueError):
            require_budget(a, b)


def test_distinct_run_ids_cannot_reuse_same_revision(tmp_path):
    a = payload(1)
    b = payload(2)
    b["revision_id"] = a["revision_id"]
    paths = (save(tmp_path, a, "a.json"), save(tmp_path, b, "b.json"))
    with pytest.raises(ValueError, match="duplicate run"):
        score_json_runs(paths, tmp_path, oracle(), "controls")
