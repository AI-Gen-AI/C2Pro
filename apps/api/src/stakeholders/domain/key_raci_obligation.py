"""TS-JV1-RACI-KEY-OBLIGATION-001: a human designation separate from the contract and RACI row."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


class KeyRaciObligationError(ValueError):
    """The requested key-obligation designation was rejected."""


@dataclass(frozen=True, slots=True)
class RaciObligationSource:
    obligation_id: UUID
    revision_id: UUID
    clause_id: UUID


@dataclass(frozen=True, slots=True)
class KeyRaciObligation:
    """Marks an existing obligation as a RACI target, without assigning any responsibility."""

    source: RaciObligationSource
    marked_by: UUID
