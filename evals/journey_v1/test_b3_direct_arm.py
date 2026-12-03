"""Mock-only B3: no network or actual contract."""
from __future__ import annotations

import copy
import json
import sys
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import direct_arm as arm  # noqa: E402

SOURCE = "Synthetic clause: EUR 100.\r\nFullwidth: Ａ.\nDelay 2%."
MODEL = "gpt-4.1-2025-04-14"


def finding(control=1, quote="EUR 100"):
    return {
        "epc_control_id": control, "title": "Synthetic", "category": "test",
        "dimension": "BUDGET", "severity_proposed": "HIGH",
        "risk_reason": "Synthetic interpretation", "source_quote": quote,
        "supporting_quotes": ["Delay 2%"], "clause_ref": "", "impact": "",
        "quote_omits_figures": False,
    }


def reply(control=1):
    return {
        "id": "synthetic-request", "model": MODEL,
        "usage": {"prompt_tokens": 123, "completion_tokens": 10},
        "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"type": "function", "function": {"name": arm.TOOL_NAME, "arguments": json.dumps({
                "findings": [finding(control)], "controls_not_found": [
                    n for n in range(1, 21) if n != control
                ],
            })}}
        ]}}],
    }


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(arm, "ATTEMPT_ROOT", tmp_path)
    monkeypatch.setenv("C2PRO_B3_OPENAI_API_KEY", "synthetic-credential")
    monkeypatch.setenv("C2PRO_B3_OPENAI_PROJECT_ID", "proj_synthetic")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json=reply(), request=httpx.Request("POST", url))

    monkeypatch.setattr(arm.httpx, "post", post)
    kwargs = dict(source=SOURCE, source_sha256=sha256(SOURCE.encode()).hexdigest(),
                  n4_run_id=str(uuid4()), contract_alias="C1", model=MODEL,
                  max_output_tokens=4096, go=True, provider_hard_limit_verified=True)
    return kwargs, calls


def test_exact_source_one_call_forced_tool_and_attempt(setup, tmp_path):
    kwargs, calls = setup
    result = arm.run_direct_arm(**kwargs)
    assert len(calls) == 1
    url, request = calls[0]
    assert url == "https://api.openai.com/v1/chat/completions"
    assert request["headers"]["OpenAI-Project"] == "proj_synthetic"
    assert request["headers"]["Authorization"] == "Bearer synthetic-credential"
    body = request["json"]
    assert body["messages"][1]["content"] == SOURCE
    assert body["tool_choice"]["function"]["name"] == arm.TOOL_NAME
    assert body["tools"][0]["function"]["strict"] is True
    assert body["parallel_tool_calls"] is False
    assert request["trust_env"] is False
    assert result["source_sha256"] == kwargs["source_sha256"]
    assert result["n4_run_id"] == kwargs["n4_run_id"]
    assert result["findings"][0]["page_start"] is None
    assert result["cost_usd"] is None
    assert result["billing_status"] == "PROVIDER_RECONCILIATION_REQUIRED"
    assert (tmp_path / "C1").stat().st_mode & 0o777 == 0o600
    with pytest.raises(arm.B3Refused, match="ATTEMPT_ALREADY"):
        arm.run_direct_arm(**kwargs)
    assert len(calls) == 1


@pytest.mark.parametrize("change", [
    {"go": False}, {"provider_hard_limit_verified": False}, {"n4_run_id": "bad"},
    {"source": ""}, {"source": SOURCE.replace("\r\n", "\n")},
    {"source_sha256": "0"*64}, {"contract_alias": "../x"}, {"model": "gpt-4.1"},
    {"max_output_tokens": True}, {"max_output_tokens": 0}, {"max_output_tokens": 32769},
])
def test_pre_admission_refusal(setup, change, tmp_path):
    kwargs, calls = setup
    with pytest.raises(arm.B3Refused):
        arm.run_direct_arm(**{**kwargs, **change})
    assert not calls and not list(tmp_path.iterdir())


@pytest.mark.parametrize("name,value", [
    ("C2PRO_B3_OPENAI_API_KEY", ""),
    ("OPENAI_API_KEY", "synthetic-credential"),
    ("C2PRO_B3_OPENAI_PROJECT_ID", "invalid"),
])
def test_dedicated_project_required(setup, monkeypatch, name, value):
    kwargs, calls = setup
    monkeypatch.setenv(name, value)
    with pytest.raises(arm.B3Refused, match="DEDICATED"):
        arm.run_direct_arm(**kwargs)
    assert not calls


def test_private_attempt_root(setup, monkeypatch):
    kwargs, calls = setup
    monkeypatch.setattr(arm, "ATTEMPT_ROOT", arm.REPO_ROOT)
    with pytest.raises(arm.B3Refused, match="PRIVATE"):
        arm.run_direct_arm(**kwargs)
    assert not calls


def test_attempt_root_is_directory(setup, monkeypatch, tmp_path):
    kwargs, calls = setup
    path = tmp_path / "file"
    path.touch()
    monkeypatch.setattr(arm, "ATTEMPT_ROOT", path)
    with pytest.raises(arm.B3Refused, match="PRIVATE"):
        arm.run_direct_arm(**kwargs)
    assert not calls


def test_template_covers_exactly_twenty_controls(monkeypatch, tmp_path):
    body = arm.build_request(SOURCE, model=MODEL, max_output_tokens=100)
    for n in range(1, 21):
        assert f"\n{n}:" in body["messages"][0]["content"]
    path = tmp_path / "taxonomy.yaml"
    path.write_text("controles: []")
    monkeypatch.setattr(arm, "TAXONOMY", path)
    with pytest.raises(arm.B3Refused, match="TAXONOMY"):
        arm.build_request(SOURCE, model=MODEL, max_output_tokens=100)


@pytest.mark.parametrize("control", range(1, 21))
@pytest.mark.parametrize("case", ["valid", "omitted", "overlap", "fabricated"])
def test_each_control_must_have_literal_finding_or_not_found(control, case):
    raw = reply(control)
    fn = raw["choices"][0]["message"]["tool_calls"][0]["function"]
    data = json.loads(fn["arguments"])
    if case == "omitted":
        data["findings"] = []
    elif case == "overlap":
        data["controls_not_found"].append(control)
    elif case == "fabricated":
        data["findings"][0]["source_quote"] = "Not in source"
    fn["arguments"] = json.dumps(data)
    if case == "valid":
        payload, usage = arm._validate_response(raw, SOURCE, MODEL)
        assert payload.findings[0].epc_control_id == control and usage["prompt_tokens"] == 123
    else:
        with pytest.raises(arm.B3Refused):
            arm._validate_response(raw, SOURCE, MODEL)


@pytest.mark.parametrize("case", [
    "model", "truncated", "no_choices", "extra_choices", "no_tool", "extra_tool",
    "wrong_type", "wrong_name", "json", "extra_property", "duplicate_absent",
    "blank_quote", "too_long_support", "missing_usage", "negative_usage",
    "boolean_usage", "missing_id", "empty_id", "bad_id", "free_text",
])
def test_invalid_response_is_not_a_result(case):
    raw = reply()
    choices = raw["choices"]
    calls = choices[0]["message"]["tool_calls"]
    fn = calls[0]["function"]
    data = json.loads(fn["arguments"])
    if case == "model": raw["model"] = "other"
    elif case == "truncated": choices[0]["finish_reason"] = "length"
    elif case == "no_choices": choices.clear()
    elif case == "extra_choices": choices.append(copy.deepcopy(choices[0]))
    elif case == "no_tool": calls.clear()
    elif case == "extra_tool": calls.append(copy.deepcopy(calls[0]))
    elif case == "wrong_type": calls[0]["type"] = "other"
    elif case == "wrong_name": fn["name"] = "other"
    elif case == "json": fn["arguments"] = "bad"
    elif case == "extra_property":
        data["extra"] = True
        fn["arguments"] = json.dumps(data)
    elif case == "duplicate_absent":
        data["controls_not_found"].append(2)
        fn["arguments"] = json.dumps(data)
    elif case in ("blank_quote", "too_long_support"):
        data["findings"][0]["supporting_quotes"] = [" " if case == "blank_quote" else "x"*1201]
        fn["arguments"] = json.dumps(data)
    elif case == "missing_usage": raw.pop("usage")
    elif case == "negative_usage": raw["usage"]["prompt_tokens"] = -1
    elif case == "boolean_usage": raw["usage"]["completion_tokens"] = True
    elif case == "missing_id": raw.pop("id")
    elif case == "empty_id": raw["id"] = ""
    elif case == "bad_id": raw["id"] = 1
    elif case == "free_text": choices[0]["message"] = {"content": "not a tool"}
    with pytest.raises(arm.B3Refused):
        arm._validate_response(raw, SOURCE, MODEL)


@pytest.mark.parametrize("case", ["timeout", "http", "invalid_json", "invalid_tool"])
def test_uncertain_or_invalid_call_cannot_retry(setup, monkeypatch, case):
    kwargs, calls = setup

    def post(url, **_kwargs):
        calls.append(url)
        request = httpx.Request("POST", url)
        if case == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if case == "http":
            return httpx.Response(429, request=request)
        if case == "invalid_json":
            return httpx.Response(200, text="bad", request=request)
        return httpx.Response(200, json={}, request=request)

    monkeypatch.setattr(arm.httpx, "post", post)
    with pytest.raises(arm.B3Refused):
        arm.run_direct_arm(**kwargs)
    with pytest.raises(arm.B3Refused, match="ATTEMPT_ALREADY"):
        arm.run_direct_arm(**kwargs)
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["truncated", "invalid_tool", "model_mismatch"])
@pytest.mark.parametrize("metadata", ["known", "missing", "partial"])
def test_rejected_functional_result_preserves_provider_observation(
    setup, monkeypatch, tmp_path, kind, metadata,
):
    kwargs, calls = setup
    raw = reply()
    if kind == "truncated":
        raw["choices"][0]["finish_reason"] = "length"
    elif kind == "invalid_tool":
        raw["choices"][0]["message"]["tool_calls"][0]["function"]["name"] = "invalid"
    else:
        raw["model"] = "gpt-other-2025-01-01"
    if metadata == "missing":
        raw.pop("id")
        raw.pop("usage")
    elif metadata == "partial":
        raw["usage"] = {"prompt_tokens": 0, "completion_tokens": None}
    raw["private_body"] = SOURCE

    def post(url, **_kwargs):
        calls.append(url)
        return httpx.Response(200, json=raw, headers={"x-request-id": "req_synthetic"},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(arm.httpx, "post", post)
    with pytest.raises(arm.B3Refused):
        arm.run_direct_arm(**kwargs)
    path = tmp_path / "C1.response.json"
    assert path.stat().st_mode & 0o777 == 0o600
    stored = path.read_text(encoding="utf-8")
    receipt = json.loads(stored)
    assert receipt["n4_run_id"] == kwargs["n4_run_id"]
    assert receipt["source_sha256"] == kwargs["source_sha256"]
    assert receipt["model_requested"] == MODEL
    assert receipt["model_observed"] == raw["model"]
    assert receipt["provider_request_id"] == "req_synthetic"
    assert receipt["completion_id"] == raw.get("id")
    assert receipt["input_tokens"] == {"known": 123, "missing": None, "partial": 0}[metadata]
    assert receipt["output_tokens"] == (10 if metadata == "known" else None)
    assert receipt["cost_usd"] is None
    assert receipt["billing_status"] == "PROVIDER_RECONCILIATION_REQUIRED"
    assert "private_body" not in stored and SOURCE not in stored
    assert "synthetic-credential" not in stored
    with pytest.raises(arm.B3Refused, match="ATTEMPT_ALREADY"):
        arm.run_direct_arm(**kwargs)
    assert len(calls) == 1
    assert path.read_text(encoding="utf-8") == stored


def test_bad_provider_metadata_is_unknown_not_zero():
    raw = {"model": "bad model\n", "id": 123,
           "usage": {"prompt_tokens": True, "completion_tokens": -1}}
    receipt = arm._response_metadata(raw, None, run_id="run", digest="hash",
                                     project="proj", model=MODEL, alias="C1")
    assert receipt["model_observed"] is None and receipt["completion_id"] is None
    assert receipt["input_tokens"] is None and receipt["output_tokens"] is None
    assert receipt["http_status"] is None and receipt["provider_request_id"] is None
    assert arm._response_metadata([], None, run_id="run", digest="hash",
                                 project="proj", model=MODEL, alias="C1")["completion_id"] is None


def test_hard_local_call_and_token_ceiling(setup, tmp_path):
    kwargs, calls = setup
    assert arm.MAX_CALLS_PER_CONTRACT == 1
    assert arm.MAX_OUTPUT_TOKENS == 32768
    with pytest.raises(arm.B3Refused, match="INVALID_OUTPUT_BOUND"):
        arm.run_direct_arm(**{**kwargs, "max_output_tokens": arm.MAX_OUTPUT_TOKENS + 1})
    assert not calls and not list(tmp_path.iterdir())
    arm.run_direct_arm(**{**kwargs, "max_output_tokens": arm.MAX_OUTPUT_TOKENS})
    assert calls[0][1]["json"]["max_completion_tokens"] == arm.MAX_OUTPUT_TOKENS
    changed = SOURCE + " changed revision"
    with pytest.raises(arm.B3Refused, match="ATTEMPT_ALREADY"):
        arm.run_direct_arm(**{**kwargs, "source": changed,
                             "source_sha256": sha256(changed.encode()).hexdigest(),
                             "n4_run_id": str(uuid4())})
    assert len(calls) == arm.MAX_CALLS_PER_CONTRACT
