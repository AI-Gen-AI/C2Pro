"""TS-JV1-ROLE-DESIGNATIONS-001: conservative, privacy-preserving contractual designations."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.stakeholders.application.contract_designations import ReadContractDesignations
from src.stakeholders.application.role_contract_evidence import (
    ContractRoleExcerpt,
    ContractRoleLocator,
)
from src.stakeholders.domain.contract_designations import ContractDesignationKind, ContractRoleKey


def _excerpt(text: str) -> ContractRoleExcerpt:
    return ContractRoleExcerpt(ContractRoleLocator(uuid4(), uuid4(), uuid4(), "3.4"), text)


@pytest.mark.parametrize(
    ("text", "key", "label"),
    [
        (
            "Se designa como coordinador de seguridad y salud.",
            ContractRoleKey.SITE_SAFETY,
            "Coordinación de seguridad y salud",
        ),
        (
            "Se designa a [PERSON_001] como responsable de calidad.",
            ContractRoleKey.QUALITY,
            "Control de calidad",
        ),
        (
            "Se designa como responsable de despliegues.",
            ContractRoleKey.RELEASE_GOVERNANCE,
            "Coordinación de despliegues",
        ),
    ],
)
async def test_only_the_formal_function_and_locator_enter_the_result(
    text: str, key: ContractRoleKey, label: str
) -> None:
    source = AsyncMock()
    excerpt = _excerpt(text)
    source.load.return_value = (excerpt,)
    tenant, project = uuid4(), uuid4()
    [result] = await ReadContractDesignations(source).execute(tenant_id=tenant, project_id=project)
    assert (result.kind, result.role_key, result.label) == (
        ContractDesignationKind.ROLE,
        key,
        label,
    )
    assert result.origin == "designado por contrato" and result.locator == excerpt.locator
    assert "[PERSON_001]" not in repr(result)
    assert not hasattr(result, "quote")
    source.load.assert_awaited_once_with(tenant_id=tenant, project_id=project)


async def test_company_designation_is_distinguished_from_a_role_without_exposing_its_name() -> None:
    source = AsyncMock()
    excerpt = _excerpt("Se designa a la sociedad Entidad Sintética, S.L. como contratista.")
    source.load.return_value = (excerpt,)
    [result] = await ReadContractDesignations(source).execute(tenant_id=uuid4(), project_id=uuid4())
    assert result.kind == ContractDesignationKind.LEGAL_ENTITY
    assert result.role_key == ContractRoleKey.CONTRACTOR
    assert result.label == "Entidad designada: contratista"
    assert result.locator == excerpt.locator
    assert "Entidad Sintética" not in repr(result)


@pytest.mark.parametrize(
    "text",
    [
        "No se designa como responsable de calidad.",
        "Se designa como responsable de calidad si se firma una modificación.",
        "Si se pide, se designa como responsable de calidad.",
        "Se designará a la persona responsable de calidad.",
        "Control de calidad: conservar las actas.",
        "Se designa a [PERSON_001].",
        "Se designa a [PERSON_001] como persona responsable del correo electrónico.",
        "Se designa a la sociedad [PERSON_001] S.L. como contratista.",
        "Se designa a la sociedad Entidad Sintética como contratista.",
        # Un condicional dentro del nombre de la sociedad tampoco designa: no se sabe a quién.
        "Se designa a la sociedad Entidad Sintética, en su caso, S.L. como contratista.",
        "Se designa a la sociedad Entidad Sintética, si procede, S.L. como contratista.",
        "Se designa a la sociedad Entidad Sintética, cuando proceda, S.L. como contratista.",
        "Se designa a la sociedad Entidad Sintética o bien Entidad Alternativa, S.L. como contratista.",
        "Se designa como responsable de calidad. El párrafo siguiente indica que es un ejemplo.",
    ],
)
async def test_negation_conditional_future_ambiguous_and_person_rows_never_become_designations(
    text: str,
) -> None:
    source = AsyncMock()
    source.load.return_value = (_excerpt(text),)
    assert (
        await ReadContractDesignations(source).execute(tenant_id=uuid4(), project_id=uuid4()) == ()
    )


async def test_no_detection_does_not_claim_the_contract_has_no_roles_or_full_coverage() -> None:
    source = AsyncMock()
    source.load.return_value = (_excerpt("Texto no concluyente."),)
    assert (
        await ReadContractDesignations(source).execute(tenant_id=uuid4(), project_id=uuid4()) == ()
    )
