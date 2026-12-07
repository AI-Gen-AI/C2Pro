import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from evals.review_engine import budget_cli

pytestmark = pytest.mark.unit


def snapshot(spent="0", held="0", open_count=0):
    return {
        "spent": Decimal(spent),
        "historical_spent": Decimal(spent),
        "held": Decimal(held),
        "open_count": open_count,
        "invalid": 0,
        "counter_spent": Decimal(spent),
        "counter_held": Decimal(held),
    }


@pytest.mark.parametrize(
    ("spent", "estimate", "decision", "code"),
    [
        ("9.99", "2", "ALLOW", 0),
        ("10", "2", "FOUNDER_DECISION", 2),
        ("13", "2", "FOUNDER_DECISION", 2),
        ("13.01", "2", "BLOCK", 3),
    ],
)
def test_budget_cli_limits(spent, estimate, decision, code):
    report, status = budget_cli.assess(snapshot(spent), Decimal(estimate))
    assert status == code
    assert report["decision"] == decision
    assert report["can_continue"] == (code == 0)
    assert Decimal(report["spent_usd"]) == Decimal(spent)
    assert Decimal(report["projected_usd"]) == Decimal(spent) + Decimal(estimate)


def test_open_receipts_do_not_admit_next_upload():
    report, code = budget_cli.assess(snapshot("2", ".50", 1), Decimal("2"))
    assert code == 4 and report["decision"] == "UNRECONCILED_RESERVATIONS"
    assert Decimal(report["projected_usd"]) == Decimal("4.5")


@pytest.mark.parametrize(
    "key,value",
    [
        ("counter_held", Decimal("1")),
        ("invalid", 1),
        ("counter_spent", Decimal("1")),
        ("spent", Decimal("NaN")),
        ("historical_spent", Decimal("-1")),
    ],
)
def test_unreconciled_ledger_fails_closed(key, value):
    data = snapshot()
    data[key] = value
    with pytest.raises(ValueError):
        budget_cli.assess(data, Decimal("2"))


def test_float_counter_still_fails_closed_in_assess():
    data = snapshot()
    data["counter_spent"] = 0.21728  # raw float, as the legacy column returns it
    with pytest.raises(ValueError):
        budget_cli.assess(data, Decimal("2"))


def test_tenant_counters_are_cast_to_numeric_at_the_sql_boundary():
    sql = " ".join(budget_cli.TENANT_STATE_SQL.split())
    assert "CAST(ai_spend_current AS numeric) AS counter_spent" in sql
    assert "CAST(ai_spend_reserved_usd AS numeric) AS counter_held" in sql


def test_pilot_shaped_snapshot_allows_after_numeric_cast():
    # Values observed read-only on the pilot (G2, #1342 7478679352), as numerics.
    data = {
        "spent": Decimal("0"),
        "historical_spent": Decimal("0.220246"),
        "held": Decimal("0.000000"),
        "open_count": 0,
        "invalid": 0,
        "counter_spent": Decimal("0.21728"),
        "counter_held": Decimal("0.000000"),
    }
    report, code = budget_cli.assess(data, Decimal("2"))
    assert code == 0
    assert report["decision"] == "ALLOW"


def config():
    return {
        "RAILWAY_PROJECT_NAME": "c2pro-projectgraph-pilot",
        "RAILWAY_ENVIRONMENT_NAME": "pilot",
        "RAILWAY_SERVICE_NAME": "C2Pro-Integrated-UAT-Worker",
        "C2PRO_N4_ENGINE": "review_global_v1",
        "C2PRO_N4_GRAPH_LEDGER_ENABLED": "1",
        "C2PRO_AI_MOCK": "0",
        "C2PRO_N12_MODE": "off",
        "C2PRO_N4_UAT_APPROVED_TENANT_ID": "11111111-1111-1111-1111-111111111111",
        "C2PRO_N4_GRAPH_RUN_USD": "2",
    }


def test_config_checks_pilot_and_uses_full_run_cap():
    env = config()
    assert budget_cli.pilot_config(env) == (
        UUID(env["C2PRO_N4_UAT_APPROVED_TENANT_ID"]),
        Decimal("2"),
    )
    env["RAILWAY_ENVIRONMENT_NAME"] = "production"
    with pytest.raises(ValueError):
        budget_cli.pilot_config(env)


def test_fixed_start_requires_timezone():
    assert budget_cli.parse_start("2026-01-01T01:00:00+01:00") == datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        budget_cli.parse_start("2026-01-01T00:00:00")


def test_main_prints_aggregate_only(monkeypatch, capsys):
    for k, v in config().items():
        monkeypatch.setenv(k, v)

    async def read(tenant, since):
        assert tenant == UUID(config()["C2PRO_N4_UAT_APPROVED_TENANT_ID"])
        assert since == datetime(2026, 1, 1, tzinfo=UTC)
        return snapshot("3.25")

    monkeypatch.setattr(budget_cli, "read_snapshot", read)
    assert budget_cli.main(["--since", "2026-01-01T00:00:00Z"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["spent_usd"] == "3.25" and data["projected_usd"] == "5.25"
    assert "tenant" not in data and "experiment_id" not in data


def test_main_sanitizes_database_error(monkeypatch, capsys):
    for k, v in config().items():
        monkeypatch.setenv(k, v)

    async def read(tenant, since):
        raise RuntimeError("PRIVATE DATABASE DETAIL")

    monkeypatch.setattr(budget_cli, "read_snapshot", read)
    assert budget_cli.main(["--since", "2026-01-01T00:00:00Z"]) == 4
    output = capsys.readouterr().out
    assert "PRIVATE" not in output
    assert json.loads(output) == {"decision": "UNVERIFIED_BUDGET", "can_continue": False}
