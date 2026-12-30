"""TS-JV1-ROLE-DESIGNATIONS-001: a conservative, read-only D5 designation recognizer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class ContractDesignationKind(StrEnum):
    ROLE = "role"
    LEGAL_ENTITY = "legal_entity"


class ContractRoleKey(StrEnum):
    CONTRACTOR = "contractor"
    QUALITY = "quality"
    SITE_SAFETY = "site_safety"
    RELEASE_GOVERNANCE = "release_governance"
    OPERATIONS_HANDOVER = "operations_handover"


@dataclass(frozen=True, slots=True)
class ContractDesignation:
    kind: ContractDesignationKind
    role_key: ContractRoleKey
    label: str


_ROLE_TERMS = {
    "responsable de calidad": (ContractRoleKey.QUALITY, "Control de calidad"),
    "coordinador de seguridad y salud": (
        ContractRoleKey.SITE_SAFETY,
        "Coordinación de seguridad y salud",
    ),
    "coordinadora de seguridad y salud": (
        ContractRoleKey.SITE_SAFETY,
        "Coordinación de seguridad y salud",
    ),
    "responsable de despliegues": (
        ContractRoleKey.RELEASE_GOVERNANCE,
        "Coordinación de despliegues",
    ),
    "responsable de entrega a operaciones": (
        ContractRoleKey.OPERATIONS_HANDOVER,
        "Coordinación de entrega a operaciones",
    ),
    "contratista": (ContractRoleKey.CONTRACTOR, "Contratista"),
}
_TERMS = "|".join(re.escape(term) for term in _ROLE_TERMS)
_ROLE = re.compile(
    rf"se designa(?: a \[(?:person_[0-9]+|redacted)\])? como (?P<role>{_TERMS})[.]?", re.IGNORECASE
)
# For legal entities this first pass recognizes an explicit corporate designation in a narrow
# Spanish form. The literal name is never returned (even a company name may include a person).
# A name containing a redaction, an identifier or a second sentence is not a safe designation.
# Un condicional dentro del nombre de la sociedad no designa a nadie: puede designar a una
# sociedad u otra según el caso, y leerlo como firme sería atribuir un rol que el contrato no da.
_CONDITIONAL = re.compile(
    r"\b(?:si|cuando|salvo|siempre que|en su caso|si procede|si aplica|cuando proceda|"
    r"eventualmente|podr[íi]a|podr[íi]an|se propone|se propondr[áa]|alternativamente|o bien|"
    r"en su defecto|sujeto a|condicionad[oa]|previa|una vez)\b",
    re.IGNORECASE,
)
_ENTITY = re.compile(
    rf"se designa a la sociedad (?P<entity>[^\[\]<>@.?!;:]{{2,120}})\bs[.]\s*(?:l|a)[.] "
    rf"como (?P<role>{_TERMS})[.]?",
    re.IGNORECASE,
)


def recognize_contract_designation(sanitized_clause: str) -> ContractDesignation | None:
    """Return an explicit known designation, or abstain; an abstention is not absence.

    Only entire recognized clauses qualify. This prevents a binding label from being extracted
    from within a conditional or longer discussion without establishing the scope of its wording.
    """
    clause = " ".join(sanitized_clause.split())
    if match := _ROLE.fullmatch(clause):
        key, label = _ROLE_TERMS[match["role"].casefold()]
        return ContractDesignation(ContractDesignationKind.ROLE, key, label)
    if match := _ENTITY.fullmatch(clause):
        if _CONDITIONAL.search(match["entity"]):
            return None
        key, label = _ROLE_TERMS[match["role"].casefold()]
        return ContractDesignation(
            ContractDesignationKind.LEGAL_ENTITY, key, f"Entidad designada: {label.lower()}"
        )
    return None
