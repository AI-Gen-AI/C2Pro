"""Closed D5 output: no contract text, entity name or excerpt can be represented."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class ContractRoleLabel(StrEnum):
    CONTRACTOR = "contractor"
    QUALITY = "quality"
    SITE_SAFETY = "site_safety"
    RELEASE_GOVERNANCE = "release_governance"
    OPERATIONS_HANDOVER = "operations_handover"


@dataclass(frozen=True, slots=True)
class ContractRoleLocation:
    clause_id: UUID
    page: int


@dataclass(frozen=True, slots=True)
class ContractRoleEvidence:
    label: ContractRoleLabel
    location: ContractRoleLocation
