"""TS-JV1-ROLE-REVIEW-001: bounded, optional D5 gap suggestions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID


class ProjectRoleProfile(StrEnum):
    EPC = "epc"
    SOFTWARE = "software"
    OTHER = "other"


class MissingRoleCode(StrEnum):
    QUALITY = "quality"
    SITE_SAFETY = "site_safety"
    RELEASE_GOVERNANCE = "release_governance"
    OPERATIONS_HANDOVER = "operations_handover"


@dataclass(frozen=True, slots=True)
class MissingRoleModelChoice:
    code: MissingRoleCode
    excerpt_ref: int
    supporting_phrase: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RoleCoverage:
    """Reviewed contractual registry for the exact covered revisions, plus accepted suggestions."""

    reviewed_revisions: frozenset[UUID]
    registered_codes: frozenset[MissingRoleCode]


class MissingRoleError(ValueError):
    """Error code without contract text or model output."""


@dataclass(frozen=True, slots=True)
class _RoleDefinition:
    label: str
    rationale: str
    profiles: frozenset[ProjectRoleProfile]
    evidence: re.Pattern[str]


_ALL = frozenset(ProjectRoleProfile)
_ROLES = {
    MissingRoleCode.QUALITY: _RoleDefinition(
        "Control de calidad",
        "Coordinar los controles de calidad que aparecen en el contrato.",
        _ALL,
        re.compile(r"\b(?:calidad|quality)\b", re.IGNORECASE),
    ),
    MissingRoleCode.SITE_SAFETY: _RoleDefinition(
        "Coordinación de seguridad y salud",
        "Coordinar la prevención y la seguridad previstas para la obra.",
        frozenset({ProjectRoleProfile.EPC}),
        re.compile(
            r"\b(?:prevenci[oó]n de riesgos|seguridad y salud|site safety)\b", re.IGNORECASE
        ),
    ),
    MissingRoleCode.RELEASE_GOVERNANCE: _RoleDefinition(
        "Coordinación de despliegues",
        "Coordinar las puestas en producción que aparecen en el contrato.",
        frozenset({ProjectRoleProfile.SOFTWARE}),
        re.compile(
            r"\b(?:despliegue\w*|puesta\w* en producci[oó]n|production release)\b", re.IGNORECASE
        ),
    ),
    MissingRoleCode.OPERATIONS_HANDOVER: _RoleDefinition(
        "Coordinación de entrega a operaciones",
        "Coordinar el traspaso a operaciones previsto en el contrato.",
        _ALL,
        re.compile(
            r"\b(?:entrega a operaciones|traspaso a operaciones|operational handover)\b",
            re.IGNORECASE,
        ),
    ),
}


def role_label(code: MissingRoleCode) -> str:
    return _ROLES[code].label


def role_rationale(code: MissingRoleCode) -> str:
    return _ROLES[code].rationale


def eligible_role_codes(profile: ProjectRoleProfile) -> frozenset[MissingRoleCode]:
    return frozenset(code for code, definition in _ROLES.items() if profile in definition.profiles)


def phrase_supports_role(code: MissingRoleCode, *, phrase: str, source: str) -> bool:
    # A label must come with an actual excerpt, not prose invented by the provider. The term
    # check is an eligibility screen, not a conclusion that a role is contractually required.
    return (
        8 <= len(phrase) <= 500
        and phrase in source
        and _ROLES[code].evidence.search(phrase) is not None
    )
