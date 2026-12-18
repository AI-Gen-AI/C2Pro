"""Fail-closed, document-scoped N4 pilot authorization.

No user-controlled switch or global route toggle: the server owner must provision
a pinned, expiring scope explicitly. Absence of the scope disables the pilot.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

_SHA = re.compile(r"^[0-9a-f]{64}$")
# Limit the selected window inventory; the exact count remains source/revision-
# bound via the scope digest and rechecked against the N2 projection before N4.
MAX_N4_ONLY_WINDOWS = 64

# INITIAL intake: the first legitimate upload of one approved PDF. It is NOT a retry: there is no predecessor
# generation/fence and no pre-declared document, revision or window count -- all of those are issued by the
# real upload/ingestion owners and credited afterwards (N2 SHA/windows are proven after ingestion).
INITIAL_KIND = "INITIAL"
INITIAL_GENERATION = 1  # the genesis generation the processing-authority owner assigns to a first ingestion
_INITIAL_ENV = "C2PRO_N4_ONLY_INITIAL_SCOPE"
_INITIAL_KEYS = frozenset({"tenant_id", "project_id", "approved_user_id", "source_sha256", "expires_at"})
_INITIAL_STATES = ("QUEUED", "PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED")
_INITIAL_READ_STATES = (*_INITIAL_STATES, "PARTIAL_UNASSESSED")
_UNCHECKED: object = object()  # sentinel: "caller did not ask for this binding" (None must still be denied when asked)


class N4OnlyPilotDenied(RuntimeError):
    """The target, caller, source, lineage or environment is not authorized."""


class N4OnlyInitialAlreadyConsumed(N4OnlyPilotDenied):
    """The one-shot INITIAL scope already produced an intake (its marker is durably committed)."""


class N4OnlyInitialHold(N4OnlyPilotDenied):
    """Explicit HOLD, raised BEFORE any effect: no accredited durable atomic one-shot claim owner is available."""


class InitialClaimOwner(Protocol):
    """Durable, atomic, multi-worker one-shot claim for an INITIAL scope digest, owned by G3/G2 (NOT implemented here).

    ``claim`` must return True for exactly ONE caller across every process/worker, and the claim must commit or
    roll back together with the intake's final commit (so a failed commit never spends the scope and a committed
    intake never leaves it claimable). No new ledger/store is introduced by this module: it only requires the port.
    """

    async def claim(self, *, tenant_id: UUID, project_id: UUID, scope_digest: str) -> bool: ...


def _require_pinned_uat_environment() -> None:
    if (
        os.getenv("RAILWAY_ENVIRONMENT_NAME", "").lower() != "pilot"
        or os.getenv("RAILWAY_ENVIRONMENT_ID")
        != os.getenv("C2PRO_N4_UAT_APPROVED_RAILWAY_ENVIRONMENT_ID")
        or not os.getenv("RAILWAY_ENVIRONMENT_ID")
    ):
        raise N4OnlyPilotDenied("N4-only permitted only in pinned UAT environment")


def _uuid(value: object) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise N4OnlyPilotDenied("invalid pilot identity") from exc


@dataclass(frozen=True)
class N4OnlyPilotScope:
    tenant_id: UUID
    project_id: UUID
    document_id: UUID
    revision_id: UUID
    source_sha256: str
    approved_user_id: UUID
    predecessor_generation: int
    predecessor_fence: int
    expected_windows: int
    expires_at: datetime

    @property
    def next_generation(self) -> int:
        return self.predecessor_generation + 1

    @property
    def digest(self) -> str:
        parts = (
            str(self.tenant_id), str(self.project_id), str(self.document_id),
            str(self.revision_id), self.source_sha256, str(self.approved_user_id),
            str(self.predecessor_generation), str(self.predecessor_fence),
            str(self.expected_windows), self.expires_at.isoformat(),
        )
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    @classmethod
    def from_environment(cls) -> N4OnlyPilotScope:
        """Execution policy: expiration disables POST and all new reservations."""
        return cls._load_environment(require_unexpired=True)

    @classmethod
    def from_environment_for_read(cls) -> N4OnlyPilotScope:
        """Read-only authority: retain historical QA after execution expiry.

        The server environment, owner, tenant, revision and signed marker must
        still match. This method MUST NOT be used by a task, POST or runner.
        Removing the server-side policy remains an explicit read revocation.
        """
        return cls._load_environment(require_unexpired=False)

    @classmethod
    def _load_environment(cls, *, require_unexpired: bool) -> N4OnlyPilotScope:
        raw = os.getenv("C2PRO_N4_ONLY_APPROVED_SCOPE")
        if not raw:
            raise N4OnlyPilotDenied("N4-only scope not provisioned")
        _require_pinned_uat_environment()
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise ValueError("object required")
            expiration = datetime.fromisoformat(str(obj["expires_at"]).replace("Z", "+00:00"))
            scope = cls(
                tenant_id=_uuid(obj["tenant_id"]),
                project_id=_uuid(obj["project_id"]),
                document_id=_uuid(obj["document_id"]),
                revision_id=_uuid(obj["revision_id"]),
                source_sha256=str(obj["source_sha256"]),
                approved_user_id=_uuid(obj["approved_user_id"]),
                predecessor_generation=int(obj["predecessor_generation"]),
                predecessor_fence=int(obj["predecessor_fence"]),
                expected_windows=int(obj["expected_windows"]),
                expires_at=expiration,
            )
        except (ValueError, TypeError, KeyError) as exc:
            raise N4OnlyPilotDenied("invalid pinned N4-only policy") from exc
        if (
            not _SHA.fullmatch(scope.source_sha256)
            or scope.expires_at.tzinfo is None
            or (require_unexpired and scope.expires_at <= datetime.now(UTC))
            or scope.predecessor_generation < 1
            or scope.predecessor_fence < 1
            or not 1 <= scope.expected_windows <= MAX_N4_ONLY_WINDOWS
            or scope.tenant_id != _uuid(os.getenv("C2PRO_N4_UAT_APPROVED_TENANT_ID"))
        ):
            raise N4OnlyPilotDenied("N4-only scope expired or not approved")
        return scope

    def check_target(
        self, *, tenant_id: object, project_id: object, document_id: object,
        revision_id: object, generation: int, scope_digest: str,
        user_id: object | None = None,
    ) -> None:
        if (
            _uuid(tenant_id) != self.tenant_id
            or _uuid(project_id) != self.project_id
            or _uuid(document_id) != self.document_id
            or _uuid(revision_id) != self.revision_id
            or type(generation) is not int or generation != self.next_generation
            or scope_digest != self.digest
            or (user_id is not None and _uuid(user_id) != self.approved_user_id)
        ):
            raise N4OnlyPilotDenied("N4-only pilot scope, source or lineage mismatch")


def pilot_marker(scope: N4OnlyPilotScope) -> dict[str, str | int]:
    return {
        "scope_digest": scope.digest,
        "revision_id": str(scope.revision_id),
        "generation": scope.next_generation,
        "source_sha256": scope.source_sha256,
        "state": "QUEUED",
    }


def _refuse_initial_marker(marker: object) -> None:
    if isinstance(marker, dict) and marker.get("scope_kind") == INITIAL_KIND:
        raise N4OnlyPilotDenied("an initial N4-only marker needs the initial verifier, not the retry verifier")


def require_marked_pilot(
    marker: object, *, tenant_id: object, project_id: object,
    document_id: object, revision_id: object, generation: int,
) -> N4OnlyPilotScope:
    _refuse_initial_marker(marker)
    if not isinstance(marker, dict):
        raise N4OnlyPilotDenied("N4-only pilot marker missing")
    scope = N4OnlyPilotScope.from_environment()
    scope.check_target(
        tenant_id=tenant_id, project_id=project_id, document_id=document_id,
        revision_id=revision_id, generation=generation,
        scope_digest=str(marker.get("scope_digest") or ""),
    )
    if (
        marker.get("revision_id") != str(scope.revision_id)
        or marker.get("source_sha256") != scope.source_sha256
        or marker.get("generation") != scope.next_generation
        or marker.get("state") not in ("QUEUED", "PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED")
    ):
        raise N4OnlyPilotDenied("N4-only marker is incomplete or changed")
    return scope


def require_readable_pilot(
    marker: object, *, tenant_id: object, project_id: object,
    document_id: object, revision_id: object, generation: int,
    user_id: object,
) -> N4OnlyPilotScope:
    """Authorize reading EXISTING N4 ledger records, never executing N4.

    The execution window may expire, but no scope is broadened: this requires
    the exact server-issued, DB-persisted marker, approved user and UAT identity.
    It has no provider, reservation, retry or task-dispatch capabilities.
    """
    _refuse_initial_marker(marker)
    if not isinstance(marker, dict):
        raise N4OnlyPilotDenied("N4-only read marker missing")
    scope = N4OnlyPilotScope.from_environment_for_read()
    scope.check_target(
        tenant_id=tenant_id, project_id=project_id, document_id=document_id,
        revision_id=revision_id, generation=generation,
        scope_digest=str(marker.get("scope_digest") or ""),
        user_id=user_id,
    )
    if (
        marker.get("revision_id") != str(scope.revision_id)
        or marker.get("source_sha256") != scope.source_sha256
        or marker.get("generation") != scope.next_generation
        or marker.get("state") not in (
            "QUEUED", "PROPOSED_N12_UNASSESSED",
            "NO_FINDINGS_UNASSESSED", "PARTIAL_UNASSESSED",
        )
    ):
        raise N4OnlyPilotDenied("N4-only read marker is incomplete or changed")
    return scope


@dataclass(frozen=True)
class N4OnlyInitialScope:
    """Server-provisioned, expiring authority for ONE first upload by ONE approved user of ONE exact PDF."""

    tenant_id: UUID
    project_id: UUID
    approved_user_id: UUID
    source_sha256: str
    expires_at: datetime

    @property
    def digest(self) -> str:
        parts = (
            INITIAL_KIND, str(self.tenant_id), str(self.project_id), str(self.approved_user_id),
            self.source_sha256, self.expires_at.isoformat(),
        )
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    @classmethod
    def from_environment(cls) -> N4OnlyInitialScope:
        """Execution policy: an expired scope denies upload, dispatch and every new effect."""
        return cls._load_environment(require_unexpired=True)

    @classmethod
    def from_environment_for_read(cls) -> N4OnlyInitialScope:
        """Read-only entitlement: survives execution expiry; removing the server-side policy revokes it.

        The digest still binds the exact expiry that was issued, so a re-provisioned scope cannot read an
        older marker. MUST NOT be used by upload, trigger or any task.
        """
        return cls._load_environment(require_unexpired=False)

    @classmethod
    def _load_environment(cls, *, require_unexpired: bool) -> N4OnlyInitialScope:
        raw = os.getenv(_INITIAL_ENV)
        if not raw:
            raise N4OnlyPilotDenied("N4-only initial scope not provisioned")
        _require_pinned_uat_environment()
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict) or set(obj) != _INITIAL_KEYS:
                raise ValueError("exact keys required")
            scope = cls(
                tenant_id=_uuid(obj["tenant_id"]), project_id=_uuid(obj["project_id"]),
                approved_user_id=_uuid(obj["approved_user_id"]), source_sha256=str(obj["source_sha256"]),
                expires_at=datetime.fromisoformat(str(obj["expires_at"]).replace("Z", "+00:00")),
            )
        except (ValueError, TypeError, KeyError) as exc:
            raise N4OnlyPilotDenied("invalid pinned N4-only initial policy") from exc
        if (
            not _SHA.fullmatch(scope.source_sha256)
            or scope.expires_at.tzinfo is None
            or (require_unexpired and scope.expires_at <= datetime.now(UTC))
            or scope.tenant_id != _uuid(os.getenv("C2PRO_N4_UAT_APPROVED_TENANT_ID"))
        ):
            raise N4OnlyPilotDenied("N4-only initial scope expired or not approved")
        return scope

    def check_actor(self, *, tenant_id: object, project_id: object, user_id: object) -> None:
        if (
            _uuid(tenant_id) != self.tenant_id
            or _uuid(project_id) != self.project_id
            or _uuid(user_id) != self.approved_user_id
        ):
            raise N4OnlyPilotDenied("N4-only initial actor, tenant or project not authorized")

    def check_source(self, sha256: str) -> None:
        if sha256 != self.source_sha256:
            raise N4OnlyPilotDenied("N4-only initial source PDF hash is not the approved one")


def initial_marker(
    scope: N4OnlyInitialScope, *, document_id: UUID, revision_id: UUID,
) -> dict[str, str | int]:
    """Marker for a first ingestion: bound to the identities the upload owners just issued. No predecessor keys."""
    return {
        "scope_kind": INITIAL_KIND,
        "scope_digest": scope.digest,
        "document_id": str(document_id),
        "revision_id": str(revision_id),
        "generation": INITIAL_GENERATION,
        "source_sha256": scope.source_sha256,
        "state": "QUEUED",
    }


def _check_initial_marker(
    scope: N4OnlyInitialScope, marker: dict[str, object], *, tenant_id: object, project_id: object,
    document_id: object, revision_id: object, generation: int, states: tuple[str, ...],
) -> None:
    if (
        _uuid(tenant_id) != scope.tenant_id
        or _uuid(project_id) != scope.project_id
        or type(generation) is not int or generation != INITIAL_GENERATION
        or marker.get("scope_digest") != scope.digest
        or marker.get("document_id") != str(_uuid(document_id))
        or marker.get("revision_id") != str(_uuid(revision_id))
        or type(marker.get("generation")) is not int or marker.get("generation") != INITIAL_GENERATION
        or marker.get("source_sha256") != scope.source_sha256
        or marker.get("state") not in states
    ):
        raise N4OnlyPilotDenied("N4-only initial marker is incomplete or changed")


def require_marked_initial(
    marker: object, *, tenant_id: object, project_id: object,
    document_id: object, revision_id: object, generation: int,
    actor_id: object = _UNCHECKED, raw_sha256: object = _UNCHECKED,
) -> N4OnlyInitialScope:
    """Verify an INITIAL marker against the server scope and the exact identities of the claimed processing grant.

    ``actor_id`` (the document creator) and ``raw_sha256`` (the document's raw PDF hash) are bound only when
    the caller passes them; once passed, ``None``/unknown is denied, never skipped.
    """
    if not isinstance(marker, dict) or marker.get("scope_kind") != INITIAL_KIND:
        raise N4OnlyPilotDenied("N4-only initial marker missing")
    scope = N4OnlyInitialScope.from_environment()
    _check_initial_marker(
        scope, marker, tenant_id=tenant_id, project_id=project_id, document_id=document_id,
        revision_id=revision_id, generation=generation, states=_INITIAL_STATES,
    )
    if actor_id is not _UNCHECKED and _uuid(actor_id) != scope.approved_user_id:
        raise N4OnlyPilotDenied("N4-only initial document was not created by the approved user")
    if raw_sha256 is not _UNCHECKED and raw_sha256 != scope.source_sha256:
        raise N4OnlyPilotDenied("N4-only initial document raw SHA is not the approved one")
    return scope


def require_readable_initial(
    marker: object, *, tenant_id: object, project_id: object, document_id: object,
    revision_id: object, generation: int, user_id: object,
) -> N4OnlyInitialScope:
    """Authorize READING an INITIAL intake: current entitlement of the approved user; no execution capability."""
    if not isinstance(marker, dict) or marker.get("scope_kind") != INITIAL_KIND:
        raise N4OnlyPilotDenied("N4-only initial read marker missing")
    scope = N4OnlyInitialScope.from_environment_for_read()
    scope.check_actor(tenant_id=tenant_id, project_id=project_id, user_id=user_id)
    _check_initial_marker(
        scope, marker, tenant_id=tenant_id, project_id=project_id, document_id=document_id,
        revision_id=revision_id, generation=generation, states=_INITIAL_READ_STATES,
    )
    return scope


@dataclass(frozen=True)
class InitialRunBinding:
    """The exact N4 run the worker owner recorded in the marker. Nothing is inferred from "latest"."""

    run_id: UUID
    fencing_token: int


def initial_run_binding(marker: dict[str, object]) -> InitialRunBinding | None:
    """Parse ``marker["n4_run"] = {"run_id", "fencing_token"[, "document_revision_id"]}`` written by G3.

    Absent => None (no run is claimed). Present but malformed/foreign => denied (never guessed or repaired).
    """
    if "n4_run" not in marker:
        return None
    binding = marker["n4_run"]
    if not isinstance(binding, dict) or not {"run_id", "fencing_token"} <= set(binding) <= {
        "run_id", "fencing_token", "document_revision_id",
    }:
        raise N4OnlyPilotDenied("N4-only run binding is malformed")
    fence = binding["fencing_token"]
    if type(fence) is not int or fence < 1:
        raise N4OnlyPilotDenied("N4-only run binding fence is invalid")
    if "document_revision_id" in binding and binding["document_revision_id"] != marker.get("revision_id"):
        raise N4OnlyPilotDenied("N4-only run binding belongs to another revision")
    return InitialRunBinding(run_id=_uuid(binding["run_id"]), fencing_token=fence)


N2_PIN_FIELDS = (
    "actor_id", "scope_digest", "tenant_id", "project_id", "document_id", "document_revision_id", "generation",
    "attempt_id", "fencing_token", "raw_pdf_sha256", "parsed_text_sha256", "projection_sha256", "total_windows",
    "max_context_chars", "overlap_chars", "window_plan_sha256",
)
_MAX_CONTEXT_CHARS = 2_000_000


@dataclass(frozen=True)
class InitialN2Pin:
    """The G3-owned, immutable N2 pin written BEFORE any run or reservation (exactly the 16 contract fields)."""

    actor_id: str
    scope_digest: str
    tenant_id: str
    project_id: str
    document_id: str
    document_revision_id: str
    generation: int
    attempt_id: str
    fencing_token: int
    raw_pdf_sha256: str
    parsed_text_sha256: str
    projection_sha256: str
    total_windows: int
    max_context_chars: int
    overlap_chars: int
    window_plan_sha256: str


def initial_n2_pin(
    marker: dict[str, object], *, scope: N4OnlyInitialScope, tenant_id: object, project_id: object,
    document_id: object, binding: InitialRunBinding | None,
) -> InitialN2Pin | None:
    """Parse ``marker["n2_projection"]`` (EXACTLY the 16 contract fields) and authenticate it by cross-binding.

    It exists before the run: absent => None; a pin alone never implies a run and is never terminal. Authentication
    is the exact equality of every identity field with the approved server scope, the request identities and the
    marker revision; when the separate ``n4_run`` binding exists its fence must be the pin's fence. The N2 projection,
    parsed-text and window-plan digests are distinct from the raw PDF SHA. Nothing is inherited (no expected window
    count, no five-field credit, no anticipated run). Malformed or foreign => denied.
    """
    if "n2_projection" not in marker:
        return None
    raw = marker["n2_projection"]
    if not isinstance(raw, dict) or set(raw) != set(N2_PIN_FIELDS):
        raise N4OnlyPilotDenied("N4-only N2 pin must carry exactly the 16 contract fields")

    def same(key: str, expected: object) -> None:
        if raw[key] != str(expected):
            raise N4OnlyPilotDenied(f"N4-only N2 pin {key} does not match the authorized identity")

    same("actor_id", scope.approved_user_id)
    same("scope_digest", scope.digest)
    same("tenant_id", _uuid(tenant_id))
    same("project_id", _uuid(project_id))
    same("document_id", _uuid(document_id))
    same("document_revision_id", marker.get("revision_id"))
    same("raw_pdf_sha256", scope.source_sha256)
    attempt = raw["attempt_id"]
    if type(attempt) is not str or str(_uuid(attempt)) != attempt:
        raise N4OnlyPilotDenied("N4-only N2 pin attempt_id is invalid")
    for key in ("generation", "fencing_token", "total_windows", "max_context_chars", "overlap_chars"):
        if type(raw[key]) is not int:
            raise N4OnlyPilotDenied(f"N4-only N2 pin {key} must be an integer")
    digests = {k: raw[k] for k in ("parsed_text_sha256", "projection_sha256", "window_plan_sha256")}
    if any(type(v) is not str or not _SHA.fullmatch(v) or v == scope.source_sha256 for v in digests.values()):
        raise N4OnlyPilotDenied("N4-only N2 pin digests are invalid or equal to the raw PDF SHA")
    if (
        raw["generation"] != INITIAL_GENERATION or raw["fencing_token"] < 1
        or not 1 <= raw["total_windows"] <= MAX_N4_ONLY_WINDOWS
        or not 1 <= raw["max_context_chars"] <= _MAX_CONTEXT_CHARS
        or not 0 <= raw["overlap_chars"] < raw["max_context_chars"]
    ):
        raise N4OnlyPilotDenied("N4-only N2 pin numeric fields are out of range")
    if binding is not None and raw["fencing_token"] != binding.fencing_token:
        raise N4OnlyPilotDenied("N4-only N2 pin fence differs from the run binding fence")
    return InitialN2Pin(**{k: raw[k] for k in N2_PIN_FIELDS})
