"""ADR-038 amendment: a project declared synthetic waives only the customer authorization.

The mark is a project-level exemption decided by the founder on 2027-01-01. These cases fix its
boundary at the policy level: the customer consent is not needed, everything else in the gate is.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from src.core.ai.document_egress_policy import (
    EgressBasis,
    EgressBlocked,
    EgressPath,
    authorize_wire,
)

_NOW = datetime(2026, 12, 25, tzinfo=UTC)
_KEY = "synthetic-test-key-never-use-as-a-credential"
_OPENAI = "https://api.openai.com/v1/responses"
_CHAT = "https://api.openai.com/v1/chat/completions"


def attestation(path: EgressPath = EgressPath.N4_GLOBAL, **changes: object) -> str:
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


def allow(*, consent: bool, project_synthetic: bool, config: str | None, **overrides: object):
    arguments: dict[str, object] = {
        "path": EgressPath.N4_GLOBAL,
        "synthetic": False,
        "consent_enabled": consent,
        "project_synthetic": project_synthetic,
        "attestation_json": config,
        "endpoint": _OPENAI,
        "model": "gpt-fixture",
        "credential": _KEY,
        "store": False,
        "now": _NOW,
    }
    return authorize_wire(**(arguments | overrides))


def test_the_mark_admits_a_send_without_a_customer_authorization() -> None:
    basis = allow(consent=False, project_synthetic=True, config=attestation())

    assert basis is EgressBasis.PROJECT_SYNTHETIC
    # The basis names why the send was allowed, so the audit log never reads as client consent.
    assert basis.value == "project_synthetic"


def test_a_project_without_the_mark_still_needs_the_customer_authorization() -> None:
    with pytest.raises(EgressBlocked):
        allow(consent=False, project_synthetic=False, config=attestation())


def test_the_mark_never_replaces_the_destination_attestation() -> None:
    """Synthetic data exempts the client's permission, not the provider's no-training controls."""
    with pytest.raises(EgressBlocked):
        allow(consent=False, project_synthetic=True, config=None)
    with pytest.raises(EgressBlocked):
        allow(
            consent=False,
            project_synthetic=True,
            config=attestation(expires_at="2020-01-01T00:00:00+00:00"),
        )
    with pytest.raises(EgressBlocked):
        allow(
            consent=False,
            project_synthetic=True,
            config=attestation(retention={"mode": "default", "max_hours": 0, "evidence_ref": "X"}),
        )


def test_the_mark_does_not_relax_the_wire_identity_checks() -> None:
    with pytest.raises(EgressBlocked):
        allow(consent=False, project_synthetic=True, config=attestation(), credential="rotated")
    with pytest.raises(EgressBlocked):
        allow(consent=False, project_synthetic=True, config=attestation(), store=True)
    with pytest.raises(EgressBlocked):
        allow(consent=False, project_synthetic=True, config=attestation(), endpoint=_CHAT)


def test_the_verified_corpus_exception_still_wins_over_the_project_mark() -> None:
    """A blob on the operator's synthetic inventory needs no attestation at all, mark or not."""
    basis = authorize_wire(
        path=EgressPath.N4_GLOBAL,
        synthetic=True,
        consent_enabled=False,
        project_synthetic=True,
        attestation_json=None,
        endpoint=_OPENAI,
        model="gpt-fixture",
        credential=_KEY,
        store=False,
        now=_NOW,
    )

    assert basis is EgressBasis.VERIFIED_CORPUS
