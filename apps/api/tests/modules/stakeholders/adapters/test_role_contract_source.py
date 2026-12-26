"""TS-JV1-ROLE-SOURCE-001: closed D5 input boundary and contract evidence scope."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.core.privacy import anonymizer
from src.core.privacy.anonymizer import PiiAnonymizationUnavailable, PiiAnonymizerService
from src.stakeholders.adapters.persistence.role_contract_source import SqlAlchemyRoleContractSource
from src.stakeholders.application.role_contract_evidence import ContractRoleSourceUnavailable


def _session(*rows: dict[str, object]) -> AsyncMock:
    result = Mock()
    result.mappings.return_value.all.return_value = list(rows)
    session = AsyncMock()
    session.execute.return_value = result
    return session


def _row(**changes: object) -> dict[str, object]:
    return {
        "clause_id": uuid4(),
        "document_id": uuid4(),
        "revision_id": uuid4(),
        "clause_code": "4.2a",
        "full_text": "El responsable de calidad informa a Nombre Ejemplo, nombre@example.invalid.",
        **changes,
    }


@pytest.mark.asyncio
async def test_role_source_returns_only_n2_then_ner_excerpt_and_safe_locator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = _row()
    analyzer = Mock()

    def _ner(*, text: str, **_: object) -> list[SimpleNamespace]:
        assert "nombre@example.invalid" not in text  # N2 already ran.
        start = text.index("Nombre Ejemplo")
        return [
            SimpleNamespace(start=start, end=start + len("Nombre Ejemplo"), entity_type="PERSON")
        ]

    analyzer.analyze.side_effect = _ner
    monkeypatch.setattr(
        PiiAnonymizerService, "_get_required_analyzer", classmethod(lambda cls: analyzer)
    )
    session = _session(row)
    tenant, project = uuid4(), uuid4()
    [excerpt] = await SqlAlchemyRoleContractSource(session).load(
        tenant_id=tenant, project_id=project
    )
    assert session.execute.await_args.args[1]["tenant_id"] == tenant
    assert session.execute.await_args.args[1]["project_id"] == project
    assert excerpt.locator.document_id == row["document_id"]
    assert excerpt.locator.revision_id == row["revision_id"]
    assert excerpt.locator.clause_id == row["clause_id"]
    assert excerpt.locator.clause == "4.2a"
    assert "responsable de calidad" in excerpt.sanitized_text
    assert "[REDACTED]" in excerpt.sanitized_text
    assert "Nombre Ejemplo" not in excerpt.sanitized_text
    assert "nombre@example.invalid" not in excerpt.sanitized_text
    assert "responsable" not in repr(excerpt)


@pytest.mark.parametrize("failure", ["missing", "processing"])
@pytest.mark.asyncio
async def test_role_source_refuses_fallback_without_storing_or_exposing_source(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    analyzer = Mock() if failure == "processing" else None
    if analyzer is not None:
        analyzer.analyze.side_effect = RuntimeError("Nombre Ejemplo")
    monkeypatch.setattr(
        PiiAnonymizerService, "_get_required_analyzer", classmethod(lambda cls: analyzer)
    )
    with pytest.raises(ContractRoleSourceUnavailable, match="anonymization_unavailable") as exc:
        await SqlAlchemyRoleContractSource(_session(_row())).load(
            tenant_id=uuid4(), project_id=uuid4()
        )
    assert isinstance(exc.value.__context__, PiiAnonymizationUnavailable)
    assert "Nombre Ejemplo" not in str(exc.value) + caplog.text


@pytest.mark.asyncio
async def test_role_source_does_not_use_a_title_as_clause_code_or_prompt_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analyzer = Mock()
    analyzer.analyze.return_value = []
    monkeypatch.setattr(
        PiiAnonymizerService, "_get_required_analyzer", classmethod(lambda cls: analyzer)
    )
    row = _row(clause_code="Persona no publicable", full_text="Responsable de calidad")
    [excerpt] = await SqlAlchemyRoleContractSource(_session(row)).load(
        tenant_id=uuid4(), project_id=uuid4()
    )
    assert excerpt.locator.clause is None
    assert "Persona no publicable" not in repr(excerpt)
    assert excerpt.sanitized_text == "Responsable de calidad"


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        ([], "approved_contract_unavailable"),
        ([_row(full_text=" ")], "contract_clause_unavailable"),
        ([_row(full_text="x" * 15_000)], "contract_source_too_large"),
        ([_row()] * 121, "contract_source_too_large"),
        ([_row(full_text="x" * 11_000) for _ in range(11)], "contract_source_too_large"),
    ],
)
@pytest.mark.asyncio
async def test_role_source_exits_before_anonymization_when_authority_or_bounds_fail(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, object]],
    error: str,
) -> None:
    ner = Mock()
    monkeypatch.setattr(PiiAnonymizerService, "_get_required_analyzer", ner)
    with pytest.raises(ContractRoleSourceUnavailable, match=error):
        await SqlAlchemyRoleContractSource(_session(*rows)).load(
            tenant_id=uuid4(), project_id=uuid4()
        )
    ner.assert_not_called()


def test_missing_model_does_not_trigger_runtime_install(monkeypatch: pytest.MonkeyPatch) -> None:
    loader = Mock()
    monkeypatch.setattr(PiiAnonymizerService, "_analyzer", None)
    monkeypatch.setattr(PiiAnonymizerService, "_get_analyzer", loader)
    monkeypatch.setattr(anonymizer, "find_spec", lambda name: None)
    with pytest.raises(PiiAnonymizationUnavailable, match="NER is unavailable"):
        PiiAnonymizerService().anonymize_document("Una cláusula", require_ner=True)
    loader.assert_not_called()


def test_strict_mode_turns_initialization_exit_into_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(PiiAnonymizerService, "_analyzer", None)
    monkeypatch.setattr(PiiAnonymizerService, "_get_analyzer", Mock(side_effect=SystemExit))
    monkeypatch.setattr(anonymizer, "find_spec", lambda name: object())
    with pytest.raises(PiiAnonymizationUnavailable, match="NER is unavailable"):
        PiiAnonymizerService().anonymize_document("Una cláusula", require_ner=True)
