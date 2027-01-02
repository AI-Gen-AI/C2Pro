"""TS-P0D-REPORT-004 - SQLAlchemy Current State Report sources.

Each domain is read through its existing repository or use case, in its own
tenant-scoped session, so a failed query in one domain cannot poison the
transaction used by another.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from src.modules.hitl.domain.entities import ReviewStatus
from src.reporting.adapters.sources import sqlalchemy_current_state_sources as module
from src.reporting.adapters.sources.sqlalchemy_current_state_sources import (
    AWAITING_DECISION_STATUSES,
    COHERENCE_DISABLED_REASON,
    SqlAlchemyCurrentStateSources,
)
from src.reporting.application.ports import SourceUnavailableError

PROJECT_ID = uuid4()
TENANT_ID = uuid4()


class _SessionLog:
    def __init__(self) -> None:
        self.opened: list[tuple[UUID, object]] = []

    def scope(self):  # noqa: ANN201
        log = self

        @asynccontextmanager
        async def _scope(tenant_id: UUID):  # noqa: ANN202
            session = object()
            log.opened.append((tenant_id, session))
            yield session

        return _scope


def _sources(log: _SessionLog, *, coherence_enabled: bool = True) -> SqlAlchemyCurrentStateSources:
    return SqlAlchemyCurrentStateSources(
        current_user=SimpleNamespace(tenant_id=TENANT_ID, id=uuid4()),
        session_scope=log.scope(),
        settings_provider=lambda: SimpleNamespace(feature_coherence_analysis=coherence_enabled),
    )


async def test_each_loader_uses_its_own_tenant_session(monkeypatch: pytest.MonkeyPatch) -> None:
    used: list[object] = []

    class _Snapshots:
        def __init__(self, session: object) -> None:
            used.append(session)

        async def latest(self, project_id: UUID, tenant_id: UUID) -> None:
            return None

    class _Alerts:
        def __init__(self, session: object, tenant_id: UUID | None = None) -> None:
            used.append(session)
            assert tenant_id == TENANT_ID

        async def list_for_project(self, project_id: UUID, tenant_id: UUID) -> list[Any]:
            return []

    monkeypatch.setattr(module, "SqlAlchemyProjectSnapshotRepository", _Snapshots)
    monkeypatch.setattr(module, "SqlAlchemyAlertRepository", _Alerts)

    log = _SessionLog()
    sources = _sources(log)
    await sources.load_health(PROJECT_ID, TENANT_ID)
    await sources.load_alerts(PROJECT_ID, TENANT_ID)

    assert [tenant for tenant, _ in log.opened] == [TENANT_ID, TENANT_ID]
    assert used[0] is log.opened[0][1]
    assert used[1] is log.opened[1][1]
    assert used[0] is not used[1]


async def test_coherence_disabled_is_unavailable_not_error() -> None:
    log = _SessionLog()
    with pytest.raises(SourceUnavailableError) as excinfo:
        await _sources(log, coherence_enabled=False).load_coherence(PROJECT_ID, TENANT_ID)
    assert excinfo.value.reason == COHERENCE_DISABLED_REASON
    assert log.opened == [], "no session is opened for a disabled feature"


async def test_coherence_enabled_reuses_the_dashboard_read(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[UUID, object, object]] = []
    summary = object()

    async def _dashboard(project_id: UUID, current_user: object, session: object) -> object:
        calls.append((project_id, current_user, session))
        return summary

    monkeypatch.setattr(module, "_read_coherence_dashboard", _dashboard)
    log = _SessionLog()
    sources = _sources(log)
    assert await sources.load_coherence(PROJECT_ID, TENANT_ID) is summary
    assert calls[0][0] == PROJECT_ID
    assert calls[0][2] is log.opened[0][1]


async def test_hitl_counts_every_awaiting_decision_status(monkeypatch: pytest.MonkeyPatch) -> None:
    counts = {
        ReviewStatus.PENDING_REVIEW_REQUIRED: 2,
        ReviewStatus.PENDING_REVIEW_CONDITIONAL: 1,
        ReviewStatus.ESCALATED: 3,
    }
    queried: list[tuple[ReviewStatus, UUID | None]] = []

    class _Queue:
        def __init__(self, session: object, tenant_id: UUID | None = None) -> None:
            assert tenant_id == TENANT_ID

        async def count_by_status(self, status: ReviewStatus, *, project_id: UUID | None = None) -> int:
            queried.append((status, project_id))
            return counts[status]

        async def list_by_status(
            self, status: ReviewStatus, *, skip: int = 0, limit: int = 50, project_id: UUID | None = None
        ) -> list[str]:
            return [f"{status.value}-{index}" for index in range(counts[status])]

    monkeypatch.setattr(module, "SqlAlchemyReviewQueueRepository", _Queue)
    result = await _sources(_SessionLog()).load_hitl(PROJECT_ID, TENANT_ID)

    assert set(AWAITING_DECISION_STATUSES) == set(counts)
    assert result.pending_count == 6
    assert len(result.items) == 6
    assert {status for status, _ in queried} == set(counts)
    assert all(project == PROJECT_ID for _, project in queried)


async def test_documents_are_read_once_with_a_bounded_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # The document repository pages with OFFSET/LIMIT and no ORDER BY, so paging
    # could repeat or skip rows. One bounded read keeps the counts honest; the
    # projection marks counts partial when total exceeds what was read.
    requested: list[tuple[UUID, UUID, int, int]] = []

    class _Documents:
        def __init__(self, session: object) -> None:
            pass

        async def list_for_project(self, tenant_id: UUID, project_id: UUID, skip: int, limit: int):  # noqa: ANN201
            requested.append((tenant_id, project_id, skip, limit))
            return ["d1", "d2"], 1500

    async def _no_revisions(session: object, tenant_id: UUID, project_id: UUID) -> dict:
        assert (tenant_id, project_id) == (TENANT_ID, PROJECT_ID)
        return {}

    monkeypatch.setattr(module, "SqlAlchemyDocumentRepository", _Documents)
    monkeypatch.setattr(module, "_load_revision_states", _no_revisions)
    result = await _sources(_SessionLog()).load_documents(PROJECT_ID, TENANT_ID)

    assert requested == [(TENANT_ID, PROJECT_ID, 0, module.MAX_DOCUMENTS)]
    assert result.documents == ["d1", "d2"]
    assert result.total == 1500
    assert result.revisions == {}


async def test_stakeholders_keep_the_repository_total(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[UUID, UUID, int]] = []

    class _UseCase:
        def __init__(self, repository: object) -> None:
            pass

        async def execute(self, project_id: UUID, tenant_id: UUID, skip: int = 0, limit: int = 100):  # noqa: ANN201
            seen.append((project_id, tenant_id, limit))
            return ["s1", "s2"], 800

    monkeypatch.setattr(module, "SqlAlchemyStakeholderRepository", lambda session: object())
    monkeypatch.setattr(module, "ListProjectStakeholdersUseCase", _UseCase)
    result = await _sources(_SessionLog()).load_stakeholders(PROJECT_ID, TENANT_ID)

    assert seen == [(PROJECT_ID, TENANT_ID, module.MAX_STAKEHOLDERS)]
    assert result.stakeholders == ["s1", "s2"]
    assert result.total == 800


async def test_budget_is_read_through_the_budget_use_case(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[UUID, UUID]] = []
    budget = object()

    class _UseCase:
        def __init__(self, repository: object) -> None:
            pass

        async def execute(self, project_id: UUID, tenant_id: UUID) -> object:
            seen.append((project_id, tenant_id))
            return budget

    monkeypatch.setattr(module, "SQLAlchemyBudgetRepository", lambda session: object())
    monkeypatch.setattr(module, "GetBudgetUseCase", _UseCase)
    assert await _sources(_SessionLog()).load_budget(PROJECT_ID, TENANT_ID) is budget
    assert seen == [(PROJECT_ID, TENANT_ID)]


async def test_wbs_is_read_from_the_persisted_procurement_items_served_to_the_wbs_tab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The live WBS rows as GET /projects/{id}/wbs serves them (SQLAlchemyWBSRepository), with the
    # project's WBS authority from the single resolver (PC-2a.3), in the same tenant session.
    seen: list[tuple[UUID, UUID]] = []
    authority = object()

    class _Governance:
        def __init__(self, session: object) -> None:
            pass

        async def read_with_authority(self, project_id: UUID, tenant_id: UUID, read: Any) -> tuple[object, object]:
            seen.append((project_id, tenant_id))
            return authority, await read()

    class _Repository:
        def __init__(self, session: object) -> None:
            pass

        async def get_by_project(self, project_id: UUID, tenant_id: UUID) -> list[str]:
            seen.append((project_id, tenant_id))
            return ["i1"]

    monkeypatch.setattr(module, "SQLAlchemyWBSRepository", _Repository)
    monkeypatch.setattr(module, "WBSGovernanceRepository", _Governance)
    loaded = await _sources(_SessionLog()).load_wbs(PROJECT_ID, TENANT_ID)
    assert loaded.items == ["i1"] and loaded.authority is authority
    assert seen == [(PROJECT_ID, TENANT_ID), (PROJECT_ID, TENANT_ID)]
    assert not hasattr(module, "WBSNodeRepository")


async def test_raci_matrix_is_read_through_the_raci_use_case(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[UUID, UUID]] = []
    matrix = object()

    class _UseCase:
        def __init__(self, *, stakeholder_repository: object, wbs_repository: object, project_repository: object,
                     wbs_authority_reader: object) -> None:
            pass

        async def execute(self, project_id: UUID, tenant_id: UUID) -> object:
            seen.append((project_id, tenant_id))
            return matrix

    monkeypatch.setattr(module, "SqlAlchemyStakeholderRepository", lambda session: object())
    monkeypatch.setattr(module, "SQLAlchemyWBSRepository", lambda session: object())
    monkeypatch.setattr(module, "SQLAlchemyProjectRepository", lambda session: object())
    monkeypatch.setattr(module, "WBSGovernanceRepository", lambda session: object())
    monkeypatch.setattr(module, "GetRaciMatrixUseCase", _UseCase)
    assert await _sources(_SessionLog()).load_raci(PROJECT_ID, TENANT_ID) is matrix
    assert seen == [(PROJECT_ID, TENANT_ID)]


# --- Discrepancias de fuentes: qué par cita+original llega al informe ---

_START = (
    '"Commencement Date" means the date on which the Employer issues written notice to '
    "the Contractor to commence the Works, which the Parties have agreed shall be 1 March 2027."
)
_DURATION = (
    "The Contractor shall complete the whole of the Works, including the passing of all "
    "tests, so as to be entitled to the Taking-Over Certificate within three hundred "
    "(300) days from the Commencement Date."
)
_QUOTE_DOC, _QUOTE_REV = str(uuid4()), str(uuid4())
_ROW_DOC, _ROW_REV = str(uuid4()), str(uuid4())
_LOCATOR, _BLOB, _UNIT = "Schedule!18", "b" * 64, "u" * 64


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _quotes() -> list[dict[str, Any]]:
    return [
        {
            "role": "verified_document_quote",
            "document_id": _QUOTE_DOC,
            "revision_id": _QUOTE_REV,
            "source_locator": "chunk:0",
            "source_quote": _START,
            "source_quote_sha256": _sha(_START),
        },
        {
            "role": "verified_document_quote",
            "document_id": _QUOTE_DOC,
            "revision_id": _QUOTE_REV,
            "source_locator": "chunk:1",
            "source_quote": _DURATION,
            "source_quote_sha256": _sha(_DURATION),
        },
    ]


def _canonical_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "document_id": _ROW_DOC,
        "revision_id": _ROW_REV,
        "source_locator": _LOCATOR,
        "blob_hash": _BLOB,
        "unit_sha256": _UNIT,
        "family": "schedule",
        "payload": {"kind": "activity", "task": "Taking-Over", "end_date": "2028-02-04"},
    }
    row.update(overrides)
    return row


def _item_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "role": "original_source_row",
        "document_id": _ROW_DOC,
        "revision_id": _ROW_REV,
        "source_locator": _LOCATOR,
        "blob_sha256": _BLOB,
        "unit_sha256": _UNIT,
        "family": "schedule",
    }
    row.update(overrides)
    return row


def _finding(**overrides: Any) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "rule_id": "DET-CRS-SCHDEAD",
        "summary": "El hito previsto supera el plazo contractual",
        "state": "PROVISIONAL",
        "scored": False,
        "requires_human_review": True,
        "compared_values": {
            "deadline_basis": "RELATIVE_TO_COMMENCEMENT",
            "commencement_date": "2027-03-01",
            "duration_days": 300,
            "contract_deadline": "2027-12-26",
            "planned_finish": "2028-02-04",
            "overrun_days": 40,
        },
        "sources": [*_quotes(), _item_row()],
    }
    finding.update(overrides)
    return finding


class _Event:
    def __init__(self, payload: Any) -> None:
        self.event_id = uuid4()
        self.occurred_at = datetime(2027, 1, 2, tzinfo=UTC)
        self.payload = payload


class _Session:
    def __init__(self, event: Any) -> None:
        self._event = event

    async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
        event = self._event
        return SimpleNamespace(scalar_one_or_none=lambda: event)


def _reader(event: Any) -> SqlAlchemyCurrentStateSources:
    @asynccontextmanager
    async def _scope(tenant_id: UUID):  # noqa: ANN202
        yield _Session(event)

    return SqlAlchemyCurrentStateSources(
        current_user=SimpleNamespace(tenant_id=TENANT_ID, id=uuid4()),
        session_scope=_scope,
        settings_provider=lambda: SimpleNamespace(feature_coherence_analysis=True),
    )


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    *,
    canonical: list[dict[str, Any]] | None = None,
    exact_quotes: list[dict[str, Any]] | None = None,
    trusted: dict[UUID, Any] | None = None,
) -> None:
    from src.analysis.adapters.graph import source_clause_evidence
    from src.documents.application import structured_source_units

    async def _revision_states(session: Any, tenant_id: UUID, project_id: UUID) -> dict[UUID, Any]:
        if trusted is not None:
            return trusted
        return {UUID(_QUOTE_DOC): SimpleNamespace(trusted=(UUID(_QUOTE_REV),), pending=None)}

    async def _units(*, session: Any, tenant_id: UUID, project_id: UUID, family: str) -> list[dict[str, Any]]:
        return canonical if canonical is not None else [_canonical_row()]

    async def _quotes_loader(*, session: Any, tenant_id: UUID, project_id: UUID) -> list[dict[str, Any]]:
        return exact_quotes if exact_quotes is not None else _quotes()

    monkeypatch.setattr(module, "_load_revision_states", _revision_states)
    monkeypatch.setattr(source_clause_evidence, "load_revision_bound_source_quotes", _quotes_loader)
    monkeypatch.setattr(structured_source_units, "load_canonical_source_units", _units)


def _payload(*findings: dict[str, Any]) -> dict[str, Any]:
    return {"state": "PROVISIONAL", "scoring_policy": "not_scored", "findings": list(findings)}


async def test_source_discrepancies_need_a_provisional_event(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    with pytest.raises(SourceUnavailableError):
        await _reader(None).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_source_discrepancies_need_the_provisional_trust_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch)
    payload = {**_payload(_finding()), "scoring_policy": "scored"}
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(payload)).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_relative_finding_reaches_the_report_with_both_quotes_and_the_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch)
    result = await _reader(_Event(_payload(_finding()))).load_source_discrepancies(PROJECT_ID, TENANT_ID)

    assert len(result["items"]) == 1
    item = result["items"][0]
    assert [source["role"] for source in item["sources"]] == [
        "verified_document_quote",
        "verified_document_quote",
        "original_source_row",
    ]
    assert item["sources"][2]["source_locator"] == _LOCATOR
    assert item["state"] == "PROVISIONAL" and item["scored"] is False


async def test_a_finding_without_the_two_literal_premises_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch)
    finding = _finding(sources=[_quotes()[0], _item_row()])
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(finding))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_quote_from_an_untrusted_revision_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, trusted={UUID(_QUOTE_DOC): SimpleNamespace(trusted=(UUID(int=1),), pending=None)})
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(_finding()))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_chunk_quote_that_is_not_literal_authority_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch, exact_quotes=[])
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(_finding()))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_quote_with_an_unreadable_document_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    broken = [{**quote, "document_id": "no-es-uuid"} for quote in _quotes()]
    finding = _finding(sources=[*broken, _item_row()])
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(finding))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_row_that_is_no_longer_the_taking_over_row_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(
        monkeypatch,
        canonical=[_canonical_row(payload={"kind": "activity", "task": "O&M year 1", "end_date": "2028-02-04"})],
    )
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(_finding()))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_a_row_that_is_not_the_current_canonical_revision_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch, canonical=[_canonical_row(unit_sha256="v" * 64)])
    with pytest.raises(SourceUnavailableError):
        await _reader(_Event(_payload(_finding()))).load_source_discrepancies(PROJECT_ID, TENANT_ID)


async def test_an_absolute_finding_keeps_its_single_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    finding = _finding(compared_values={}, sources=[_quotes()[0], _item_row()])
    result = await _reader(_Event(_payload(finding))).load_source_discrepancies(PROJECT_ID, TENANT_ID)
    assert [source["role"] for source in result["items"][0]["sources"]] == [
        "verified_document_quote",
        "original_source_row",
    ]


async def test_the_report_is_capped_at_twenty_five_current_findings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch)
    findings = [_finding() for _ in range(26)]
    result = await _reader(_Event(_payload(*findings))).load_source_discrepancies(PROJECT_ID, TENANT_ID)
    assert len(result["items"]) == 25
