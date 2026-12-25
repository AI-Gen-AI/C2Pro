"""TS-SEC-AI-EGRESS-001: project disclosure, provider evidence and synthetic custody."""

import json
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from src.core.ai.document_egress_policy import (
    EgressBlocked,
    EgressPath,
    authorize_wire,
    is_corpus_revision,
)

_NOW = datetime(2026, 12, 25, tzinfo=UTC)
_KEY = "synthetic-test-key-never-use-as-a-credential"
_OPENAI = "https://api.openai.com/v1/responses"
_CHAT = "https://api.openai.com/v1/chat/completions"
_ANTHROPIC = "https://api.anthropic.com/v1/messages"


def attestation(path=EgressPath.N4_GLOBAL, **changes):
    item = {
        "provider": "openai",
        "endpoint": _OPENAI,
        "models": ["gpt-fixture"],
        "credential_sha256": sha256(_KEY.encode()).hexdigest(),
        "agreement_ref": "DPA-TEST-93",
        "no_training": True,
        "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "FACT-TEST-8"},
        "expires_at": "2026-12-30T00:00:00+00:00",
    } | changes
    return json.dumps({path.value: item})


def allow(
    path=EgressPath.N4_GLOBAL,
    *,
    synthetic=False,
    consent=True,
    config=None,
    url=_OPENAI,
    key=_KEY,
    model="gpt-fixture",
    store=False,
):
    return authorize_wire(
        path=path,
        synthetic=synthetic,
        consent_enabled=consent,
        attestation_json=config,
        endpoint=url,
        model=model,
        credential=key,
        store=store,
        now=_NOW,
    )


def test_real_document_needs_active_consent_and_live_dpa_at_actual_destination():
    assert allow(config=attestation()).value == "customer_authorization"
    assert (
        allow(
            EgressPath.N4_DIRECT,
            config=attestation(EgressPath.N4_DIRECT, endpoint=_CHAT),
            url=_CHAT,
        ).value
        == "customer_authorization"
    )
    for path in (EgressPath.N3, EgressPath.N4_LEGACY):
        assert (
            allow(
                path,
                config=attestation(path, provider="anthropic", endpoint=_ANTHROPIC),
                url=_ANTHROPIC,
                store=None,
            ).value
            == "customer_authorization"
        )
    for switch in (
        {"config": None},
        {"consent": False, "config": attestation()},
        {"config": attestation(), "url": "https://elsewhere.invalid/v1/responses"},
        {"config": attestation(), "key": "rotated"},
        {"config": attestation(), "model": "alternate"},
        {"config": attestation(), "store": True},
        {"config": attestation(expires_at="2026-12-24T00:00:00Z")},
        {"config": attestation(retention=None)},
        {
            "config": attestation(
                retention={"mode": "default", "max_hours": 720, "evidence_ref": "FACT-TEST-8"}
            )
        },
        {"config": attestation(no_training="true")},
    ):
        with pytest.raises(EgressBlocked):
            allow(**switch)


def test_corpus_exception_matches_operator_owned_blob_inventory_never_state_flag():
    key = "1" * 64
    assert is_corpus_revision(blob_hash=key, operator_json=json.dumps([key]))
    assert not is_corpus_revision(blob_hash=key, operator_json=json.dumps(["2" * 64]))
    assert not is_corpus_revision(blob_hash=key, operator_json=json.dumps([key, "bad"]))
    assert not is_corpus_revision(blob_hash=key, operator_json=json.dumps({"synthetic": True}))
    assert allow(synthetic=True, consent=False).value == "verified_corpus"
    with pytest.raises(EgressBlocked):
        allow(synthetic=True, consent=False, store=True)


def test_bounded_minimum_requires_explicit_policy_and_actual_evidence():
    base = {"mode": "minimum_verified", "max_hours": 72, "evidence_ref": "FACT-TEST-9"}
    assert allow(config=attestation(retention=base)).value == "customer_authorization"
    for patch in (
        {"max_hours": 0},
        {"max_hours": True},
        {"max_hours": 721},
        {"evidence_ref": ""},
        {"mode": "zero"},
        {"mode": "default"},
    ):
        with pytest.raises(EgressBlocked):
            allow(config=attestation(retention=base | patch))
