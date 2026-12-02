from decimal import Decimal as D

import pytest

from scripts import journey_v1_pilot_preflight as preflight


@pytest.fixture
def pilot_env(monkeypatch):
    monkeypatch.delenv("C2PRO_JV1_PROFILE", raising=False)
    values = {
        "RAILWAY_PROJECT_NAME": "c2pro-projectgraph-pilot",
        "RAILWAY_ENVIRONMENT_NAME": "pilot",
        "RAILWAY_SERVICE_NAME": "C2Pro-Integrated-UAT-API",
        "C2PRO_N4_GRAPH_LEDGER_ENABLED": "1",
        "C2PRO_N4_GRAPH_PRIMARY_PROVIDER": "openai",
        "C2PRO_N4_MODEL": "gpt-4.1-2025-04-14",
        "C2PRO_N4_DIRECT_OPENAI_ROUTE": '{"provider":"openai","model":"gpt-4.1-2025-04-14"}',
        "C2PRO_N4_GRAPH_RUN_USD": "5",
        "C2PRO_N4_GRAPH_WINDOW_USD": "0.40",
        "C2PRO_N4_GRAPH_WINDOW_CHARS": "12000",
        "C2PRO_N4_GRAPH_OVERLAP_CHARS": "400",
        "C2PRO_N12_MODE": "off",
        "C2PRO_AI_MOCK": "0",
        "C2PRO_SKIP_HITL": "0",
        "C2PRO_DIRECT_FALLBACK_ENABLED": "0",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(preflight.shutil, "which", lambda _: "/usr/bin/tesseract")


def test_actual_bridge_limits(pilot_env):
    assert preflight.check_config() == (D("5"), D("0.40"), 12000, 400)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("C2PRO_N4_GRAPH_RUN_USD", "5.01"),
        ("C2PRO_N4_GRAPH_WINDOW_USD", "0.41"),
        ("C2PRO_N4_GRAPH_WINDOW_CHARS", "999"),
        ("C2PRO_N4_GRAPH_PRIMARY_PROVIDER", "anthropic"),
        ("C2PRO_N4_GRAPH_LEDGER_ENABLED", "0"),
        ("C2PRO_N12_MODE", "on"),
        ("C2PRO_AI_MOCK", "1"),
        ("C2PRO_SKIP_HITL", "1"),
        ("C2PRO_DIRECT_FALLBACK_ENABLED", "1"),
        ("RAILWAY_ENVIRONMENT_NAME", "production"),
    ],
)
def test_bad_configuration_denied(pilot_env, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(preflight.PreflightError):
        preflight.check_config()


def test_no_tesseract(pilot_env, monkeypatch):
    monkeypatch.setattr(preflight.shutil, "which", lambda _: None)
    with pytest.raises(preflight.PreflightError, match="TESSERACT"):
        preflight.check_config()


def snapshot(**overrides):
    fields = {
        "cap": D("5"),
        "counter_spent": D("2"),
        "counter_reserved": D("0.5"),
        "settled_before_reset": D("1"),
        "settled_since_reset": D("1.8"),
        "active": D("0.5"),
        "uncertain": D("0"),
        "tenant_active": True,
    }
    fields.update(overrides)
    return fields


def test_budget_uses_counter_once_and_retains_prior_period_spend():
    result = preflight.check_budget(snapshot(), D("0.40"))
    assert result["settled"] == D("3")
    assert result["total_after_reservation"] == D("3.90")


def test_exact_boundary_and_overage():
    assert preflight.check_budget(
        snapshot(counter_spent=D("3.1")),
        D("0.40"),
    )["total_after_reservation"] == D("5")
    with pytest.raises(preflight.PreflightError, match="LIMIT"):
        preflight.check_budget(snapshot(counter_spent=D("3.100001")), D("0.40"))


@pytest.mark.parametrize(
    "changes",
    [
        {"counter_reserved": D("0.4")},
        {"uncertain": D("0.1"), "active": D("0.4")},
        {"cap": D("5.01")},
        {"counter_spent": D("NaN")},
        {"tenant_active": False},
    ],
)
def test_budget_fail_closed(changes):
    with pytest.raises(preflight.PreflightError):
        preflight.check_budget(snapshot(**changes), D("0.40"))


def test_schema_requires_exact_nonempty_head_set():
    preflight.check_schema(("a", "b"), ("b", "a"))
    for current in ((), ("a",), ("a", "c")):
        with pytest.raises(preflight.PreflightError, match="ALEMBIC"):
            preflight.check_schema(("a", "b"), current)


@pytest.mark.parametrize(
    ("profile", "run", "window", "ok"),
    [
        (None, "5", "0.30", True),
        (None, "0.10", "0.08", True),
        ("smoke", "0.10", "0.10", True),
        ("smoke", "0.10", "0.06", True),
        ("smoke", "0.100001", "0.06", False),
        ("smoke", "0.10", "0.100001", False),
        ("smoke", "0.10", "0", False),
        (None, "5", "0.400001", False),
        ("smkoe", "0.10", "0.06", False),
    ],
)
def test_smoke_profile_and_window_upper_bound(pilot_env, monkeypatch, profile, run, window, ok):
    if profile is not None:
        monkeypatch.setenv("C2PRO_JV1_PROFILE", profile)
    monkeypatch.setenv("C2PRO_N4_GRAPH_RUN_USD", run)
    monkeypatch.setenv("C2PRO_N4_GRAPH_WINDOW_USD", window)
    if ok:
        assert preflight.check_config()[:2] == (D(run), D(window))
    else:
        with pytest.raises(preflight.PreflightError):
            preflight.check_config()


@pytest.mark.parametrize(("model", "route_model", "error"), [
    ("gpt-4.1", "gpt-4.1", "N4_MODEL_NOT_DATED"),
    ("gpt-4.1", "gpt-4.1-2025-04-14", "N4_MODEL_ROUTE_MISMATCH"),
    ("gpt-4.1-2025-04-14", "gpt-4.1", "N4_MODEL_ROUTE_MISMATCH"),
])
def test_exact_dated_openai_route(pilot_env, monkeypatch, model, route_model, error):
    monkeypatch.setenv("C2PRO_N4_MODEL", model)
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", '{"provider":"openai","model":"' + route_model + '"}')
    with pytest.raises(preflight.PreflightError, match=error):
        preflight.check_config()
