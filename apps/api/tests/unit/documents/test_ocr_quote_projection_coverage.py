"""ADR-034 OCR projection: real provenance logic with isolated SQL responses.

No PostgreSQL, private contract data, worker, or model is needed for these
unit tests. Compiled SELECT predicates are checked separately from returned
row handling; these tests do not replace the real-DB isolation suite.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.application.dtos import AlertResponse
from src.alerts.application.ocr_quote_projection import _attach, attach_ocr_quote_boxes
from src.analysis.domain.selective_review import (
    CANDIDATE,
    KEY,
    SCHEMA,
    alert_id,
    quote_fields,
    risk_hash,
)
from src.analysis.domain.trust import CandidateBinding, artifact_digest
from src.documents.application.page_span_lineage import PAGE_SPANS_KEY, record_revision_page_spans
from src.documents.domain.ocr_geometry import OCR_BOXES_KEY, words_from_tesseract


@pytest.fixture
def scope():
    tenant, project, document, revision, artifact = (uuid4() for _ in range(5))
    source = "PAYMENT DUE"
    blob_hash = "a" * 64
    digest = sha256(source.encode()).hexdigest()
    words = words_from_tesseract(source, {
        "text": ["PAYMENT", "DUE"], "left": [10, 40], "top": [20, 20],
        "width": [20, 15], "height": [10, 10],
    }, 100, 100)
    metadata = {"parsed_text": source, "parsed_text_revision_id": str(revision)}
    record_revision_page_spans(
        metadata, parsed_text=source, revision_id=revision, blob_hash=blob_hash,
        parsed_payload={
            "file_format": ".pdf",
            "text_blocks": [{"text": source, "page": 1, "ocr": True, "ocr_word_boxes": words}],
            "document_coverage": {
                "origin": "pdf_file_parser",
                "source_inventory": {"inspection_available": True, "source_pages": 1},
                "page_analysis": [{"page": 1, "status": "OCR_ONLY", "reason": "no_native_text"}],
            },
        },
    )
    citation = {
        "text": source, "status": "VERIFIED_EXACT", "actual_page": 1,
        "claimed_page": 1, "original_sha256": digest, "ambiguous": False,
        "occurrences": 1, "original_spans": [{"page": 1, "start": 0, "end": len(source)}],
    }
    risks = [
        {"title": "Payment", "verification_citations": [citation]},
        {"title": "Ambiguous", "verification_citations": [{**citation, "ambiguous": True}]},
    ]
    payload = {"extracted_risks": risks}
    binding = CandidateBinding(artifact, document, 1, artifact_digest(payload))
    candidate = SimpleNamespace(payload=payload, document_revision_id=revision)
    responses = []
    stored = []
    for ordinal, risk in enumerate(risks):
        finding_hash = risk_hash(risk)
        aid = alert_id(tenant, revision, finding_hash)
        public = {
            "document_id": str(document), "document_revision_id": str(revision),
            "finding_hash": finding_hash, "quotes": quote_fields(risk),
        }
        raw = {
            **deepcopy(public),
            KEY: {
                "schema": SCHEMA, "kind": CANDIDATE, "binding": binding.as_json(),
                "ordinal": ordinal, "finding_hash": finding_hash,
            },
        }
        responses.append(AlertResponse(
            id=aid, tenant_id=tenant, project_id=project, rule_code="TEST",
            category="LEGAL", severity="high", status="open", message="Synthetic alert",
            created_at=datetime.now(UTC), alert_metadata=public,
        ))
        stored.append((aid, raw))
    return SimpleNamespace(
        tenant=tenant, project=project, document=document, revision=revision,
        rev=SimpleNamespace(revision_id=revision, blob_hash=blob_hash),
        source=source, metadata=metadata, binding=binding, candidate=candidate,
        responses=responses, stored=stored,
    )


def _session(source_row, rows=(), candidate=None):
    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = [
        Mock(first=Mock(return_value=source_row)),
        Mock(all=Mock(return_value=rows)),
    ]
    session.scalar.return_value = candidate
    return session


async def _project(scope, session, alerts=None):
    await attach_ocr_quote_boxes(
        session, tenant_id=scope.tenant, project_id=scope.project,
        alerts=scope.responses if alerts is None else alerts,
    )


def _assert_read_only(session):
    for call in [*session.execute.call_args_list, *session.scalar.call_args_list]:
        assert call.args[0].is_select
    session.add.assert_not_called()
    session.flush.assert_not_awaited()
    session.commit.assert_not_awaited()
    session.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_project_real_boxes_and_cache_candidate_within_scoped_read(scope):
    before = deepcopy(scope.candidate.payload)
    stored_before = deepcopy(scope.stored)
    response = scope.responses[0]
    response.alert_metadata["quotes"][0]["boxes"] = [{"page": 999}]
    session = _session((scope.metadata, scope.rev), scope.stored, scope.candidate)

    await _project(scope, session)

    quotes = response.model_dump()["alert_metadata"]["quotes"]
    assert quotes[0]["boxes"] == [
        {"page": 1, "x0": 0.1, "y0": 0.2, "x1": pytest.approx(0.3), "y1": pytest.approx(0.3)},
        {"page": 1, "x0": 0.4, "y0": 0.2, "x1": pytest.approx(0.55), "y1": pytest.approx(0.3)},
    ]
    assert "boxes" not in scope.responses[1].alert_metadata["quotes"][0]
    assert scope.candidate.payload == before
    assert scope.stored == stored_before
    assert session.execute.await_count == 2  # one source, one alert batch
    session.scalar.assert_awaited_once()  # same immutable candidate reused
    queries = [call.args[0] for call in session.execute.call_args_list + session.scalar.call_args_list]
    for query in queries:
        values = query.compile().params.values()
        assert scope.tenant in values and scope.project in values
    assert scope.document in queries[0].compile().params.values()
    assert scope.revision in queries[0].compile().params.values()
    candidate_params = queries[2].compile().params.values()
    assert scope.binding.artifact_id in candidate_params
    assert scope.binding.artifact_hash in candidate_params
    assert scope.revision in candidate_params
    _assert_read_only(session)


@pytest.mark.asyncio
async def test_skip_foreign_unverified_and_malformed_responses_without_database(scope):
    original = scope.responses[0]
    foreign_tenant = original.model_copy(update={"tenant_id": uuid4()}, deep=True)
    foreign_project = original.model_copy(update={"project_id": uuid4()}, deep=True)
    no_metadata = original.model_copy(update={"alert_metadata": None}, deep=True)
    no_quotes = original.model_copy(update={"alert_metadata": {}}, deep=True)
    unverified = original.model_copy(deep=True)
    unverified.alert_metadata["quotes"] = [
        {"status": "NOT_VERIFIED", "text": "No match", "boxes": [{"page": 9}]},
        "malformed historical entry",
    ]
    bad_document = original.model_copy(deep=True)
    bad_document.alert_metadata["document_id"] = "invalid"
    bad_document.alert_metadata["quotes"][0]["boxes"] = [{"page": 9}]
    session = _session(None)

    await _project(scope, session, [
        foreign_tenant, foreign_project, no_metadata, no_quotes, unverified, bad_document,
    ])

    session.execute.assert_not_awaited()
    session.scalar.assert_not_awaited()
    assert "boxes" not in unverified.alert_metadata["quotes"][0]
    assert unverified.alert_metadata["quotes"][1] == "malformed historical entry"
    assert "boxes" not in bad_document.alert_metadata["quotes"][0]
    _assert_read_only(session)


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", [
    "missing_row", "invalid_metadata", "missing_map", "missing_text", "schema",
    "revision", "blob", "text_digest", "stale_lineage", "excluded_page",
])
async def test_refuse_stale_or_unlocatable_geometry(scope, defect):
    metadata = deepcopy(scope.metadata)
    rid = str(scope.revision)
    geometry = metadata[OCR_BOXES_KEY][rid]
    if defect == "missing_row":
        row = None
    elif defect == "invalid_metadata":
        row = ("not a mapping", scope.rev)
    else:
        if defect == "missing_map":
            metadata.pop(OCR_BOXES_KEY)
        elif defect == "missing_text":
            metadata.pop("parsed_text")
        elif defect == "schema":
            geometry["schema"] = "unknown"
        elif defect == "revision":
            geometry["revision_id"] = str(uuid4())
        elif defect == "blob":
            geometry["blob_hash"] = "b" * 64
        elif defect == "text_digest":
            geometry["parsed_text_sha256"] = "b" * 64
        elif defect == "stale_lineage":
            metadata["parsed_text_revision_id"] = str(uuid4())
        elif defect == "excluded_page":
            metadata[PAGE_SPANS_KEY][rid]["pages"][0]["status"] = "OCR_REPLACED_SUSPECT"
        row = (metadata, scope.rev)
    response = scope.responses[0]
    response.alert_metadata["quotes"][0]["boxes"] = [{"page": 99}]
    session = _session(row)

    await _project(scope, session, [response])

    assert "boxes" not in response.alert_metadata["quotes"][0]
    session.execute.assert_awaited_once()
    session.scalar.assert_not_awaited()
    _assert_read_only(session)


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", [
    "not_mapping", "missing_marker", "wrong_kind", "invalid_binding", "foreign_binding",
    "invalid_finding_hash", "wrong_finding_hash", "wrong_document", "wrong_revision",
    "missing_candidate", "tampered_payload", "candidate_revision",
])
async def test_refuse_unbound_alert_or_changed_candidate(scope, defect):
    aid, original = scope.stored[0]
    stored = deepcopy(original)
    candidate = deepcopy(scope.candidate)
    expect_lookup = defect in {"missing_candidate", "tampered_payload", "candidate_revision"}
    if defect == "not_mapping":
        stored = "invalid"
    elif defect == "missing_marker":
        stored.pop(KEY)
    elif defect == "wrong_kind":
        stored[KEY]["kind"] = "trusted_projection"
    elif defect == "invalid_binding":
        stored[KEY]["binding"] = None
    elif defect == "foreign_binding":
        stored[KEY]["binding"]["document_id"] = str(uuid4())
    elif defect == "invalid_finding_hash":
        stored[KEY]["finding_hash"] = None
    elif defect == "wrong_finding_hash":
        stored[KEY]["finding_hash"] = "wrong"
    elif defect == "wrong_document":
        stored["document_id"] = str(uuid4())
    elif defect == "wrong_revision":
        stored["document_revision_id"] = str(uuid4())
    elif defect == "missing_candidate":
        candidate = None
    elif defect == "tampered_payload":
        candidate.payload["extracted_risks"][0]["title"] = "Changed"
    elif defect == "candidate_revision":
        candidate.document_revision_id = uuid4()
    response = scope.responses[0]
    response.alert_metadata["quotes"][0]["boxes"] = [{"page": 99}]
    session = _session((scope.metadata, scope.rev), [(aid, stored)], candidate)

    await _project(scope, session, [response])

    assert "boxes" not in response.alert_metadata["quotes"][0]
    assert session.execute.await_count == 2
    assert session.scalar.await_count == int(expect_lookup)
    _assert_read_only(session)


@pytest.mark.parametrize("defect", [
    "no_marker", "wrong_ordinal", "bad_risks", "bad_risk", "wrong_hash",
    "invalid_status", "changed_public_quote", "non_list_citations",
])
def test_attach_refuses_invalid_candidate_membership(scope, defect):
    public = deepcopy(scope.responses[0].alert_metadata)
    stored = deepcopy(scope.stored[0][1])
    candidate = deepcopy(scope.candidate)
    if defect == "no_marker":
        stored.pop(KEY)
    elif defect == "wrong_ordinal":
        stored[KEY]["ordinal"] = 20
    elif defect == "bad_risks":
        candidate.payload["extracted_risks"] = None
    elif defect == "bad_risk":
        candidate.payload["extracted_risks"][0] = "invalid"
    elif defect == "wrong_hash":
        stored[KEY]["finding_hash"] = "wrong"
    elif defect == "invalid_status":
        risk = candidate.payload["extracted_risks"][0]
        risk["verification_citations"][0]["status"] = "INVALID"
        stored[KEY]["finding_hash"] = risk_hash(risk)
    elif defect == "changed_public_quote":
        public["quotes"][0]["text"] = "Changed literal"
    elif defect == "non_list_citations":
        risk = candidate.payload["extracted_risks"][0]
        risk["verification_citations"] = tuple(risk["verification_citations"])
        stored[KEY]["finding_hash"] = risk_hash(risk)
    before = deepcopy(public)
    geometry = scope.metadata[OCR_BOXES_KEY][str(scope.revision)]

    _attach(public, stored, candidate, scope.source, geometry, {1: (0, len(scope.source))})

    assert public == before
