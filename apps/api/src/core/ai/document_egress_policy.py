"""TS-SEC-AI-EGRESS-001: evaluate documentary AI disclosure against actual transport facts."""

from __future__ import annotations

import json
import re
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from hmac import compare_digest
from typing import Any


class EgressPath(StrEnum):
    N3 = "n3"
    N4_DIRECT = "n4_direct"
    N4_GLOBAL = "n4_global"
    N4_LEGACY = "n4_legacy"
    RAG_EMBEDDINGS = "rag_embeddings"
    RAG_ANSWER = "rag_answer"


class EgressBasis(StrEnum):
    CUSTOMER_AUTHORIZATION = "customer_authorization"
    VERIFIED_CORPUS = "verified_corpus"
    # The project is declared synthetic/test (audited mark, ADR-038): there is no client whose
    # authorization to obtain, so only the customer consent is waived. The destination
    # attestation still applies.
    PROJECT_SYNTHETIC = "project_synthetic"


class EgressBlocked(RuntimeError):
    def __init__(self) -> None:
        super().__init__("DOCUMENT_AI_EGRESS_BLOCKED")


CORPUS = "C2PRO_GRAPH_AI_SYNTHETIC_CORPUS_SHA256"

_CHAT = "https://api.openai.com/v1/chat/completions"
_RESPONSES = "https://api.openai.com/v1/responses"
_ANTHROPIC = "https://api.anthropic.com/v1/messages"
OPENAI_EMBEDDINGS = "https://api.openai.com/v1/embeddings"
_ENDPOINTS = {
    EgressPath.N3: {_ANTHROPIC: "anthropic"},
    EgressPath.N4_DIRECT: {_CHAT: "openai", _ANTHROPIC: "anthropic"},
    EgressPath.N4_GLOBAL: {_RESPONSES: "openai"},
    EgressPath.N4_LEGACY: {_ANTHROPIC: "anthropic"},
    EgressPath.RAG_EMBEDDINGS: {OPENAI_EMBEDDINGS: "openai"},
    EgressPath.RAG_ANSWER: {_ANTHROPIC: "anthropic"},
}
_SHA = re.compile(r"[0-9a-f]{64}")
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{1,127}")
_POLICY_KEYS = frozenset(
    {
        "provider",
        "endpoint",
        "models",
        "credential_sha256",
        "agreement_ref",
        "no_training",
        "retention",
        "expires_at",
    }
)


def _parse_operator_json(raw: str | None) -> Any:
    if not raw or len(raw) > 30_000:
        return None
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


def is_corpus_revision(*, blob_hash: str, operator_json: str | None) -> bool:
    """The caller provides the stored revision hash, never a client-owned label."""
    hashes = _parse_operator_json(operator_json)
    return (
        type(hashes) is list
        and len(hashes) <= 256
        and all(type(value) is str and _SHA.fullmatch(value) for value in hashes)
        and blob_hash in hashes
    )


def _path_attestation(path: EgressPath, raw: str | None) -> dict[str, Any]:
    routes = _parse_operator_json(raw)
    if not isinstance(routes, dict):
        raise EgressBlocked()
    entry = routes.get(path.value)
    if type(entry) is not dict or entry.keys() != _POLICY_KEYS:
        raise EgressBlocked()
    return entry


def _retention_is_verified(retention: Any) -> bool:
    # This is an operational attestation, not provider discovery. Unknown or
    # infinite retention and a provider's default without evidence never pass.
    if type(retention) is not dict or retention.keys() != {"mode", "max_hours", "evidence_ref"}:
        return False
    hours = retention["max_hours"]
    mode = retention["mode"]
    ref = retention["evidence_ref"]
    return (
        type(ref) is str
        and bool(_REFERENCE.fullmatch(ref))
        and type(hours) is int
        and ((mode == "zero" and hours == 0) or (mode == "minimum_verified" and 0 < hours <= 720))
    )


def _agreement_is_live(entry: dict[str, Any], now: datetime) -> bool:
    reference = entry["agreement_ref"]
    try:
        expires = datetime.fromisoformat(entry["expires_at"])
    except (TypeError, ValueError):
        return False
    return (
        type(reference) is str
        and bool(_REFERENCE.fullmatch(reference))
        and entry["no_training"] is True
        and _retention_is_verified(entry["retention"])
        and expires.tzinfo is not None
        and now.tzinfo is not None
        and now < expires
    )


def authorize_wire(
    *,
    path: EgressPath,
    synthetic: bool,
    consent_enabled: bool,
    attestation_json: str | None,
    endpoint: str,
    model: str,
    credential: str,
    store: bool | None,
    now: datetime,
    project_synthetic: bool = False,
) -> EgressBasis:
    """Require explicit proof for the destination that is about to receive document data."""
    provider = _ENDPOINTS[path].get(endpoint)
    if (
        provider is None
        or not model
        or not credential
        or (provider == "openai" and endpoint != OPENAI_EMBEDDINGS and store is not False)
        or (endpoint == OPENAI_EMBEDDINGS and store is not None)
    ):
        raise EgressBlocked()
    if synthetic:
        return EgressBasis.VERIFIED_CORPUS
    if not consent_enabled and not project_synthetic:
        raise EgressBlocked()
    attestation = _path_attestation(path, attestation_json)
    digest = attestation["credential_sha256"]
    models = attestation["models"]
    if (
        not _agreement_is_live(attestation, now)
        or attestation["provider"] != provider
        or attestation["endpoint"] != endpoint
        or type(models) is not list
        or not all(type(value) is str for value in models)
        or model not in models
        or type(digest) is not str
        or not _SHA.fullmatch(digest)
        or not compare_digest(digest, sha256(credential.encode("utf-8")).hexdigest())
    ):
        raise EgressBlocked()
    return (
        EgressBasis.PROJECT_SYNTHETIC if project_synthetic else EgressBasis.CUSTOMER_AUTHORIZATION
    )


def require_usable_attestation(path: EgressPath, raw: str | None, now: datetime) -> None:
    entry = _path_attestation(path, raw)
    endpoint = entry["endpoint"]
    if (
        type(endpoint) is not str
        or _ENDPOINTS[path].get(endpoint) != entry["provider"]
        or not _agreement_is_live(entry, now)
    ):
        raise EgressBlocked()
