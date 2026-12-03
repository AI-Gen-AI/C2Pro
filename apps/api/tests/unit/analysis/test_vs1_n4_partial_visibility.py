"""VS-1 focal regressions: no approval, no unsafe retry, source-pin reads."""
from __future__ import annotations

from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.analysis.adapters.graph import n4_governed_bridge as bridge
from src.analysis.adapters.graph import nodes
from src.documents.adapters.http.router import (
    read_n4_partial_findings,
    reprocess_document_endpoint,
)
from src.documents.application.page_span_lineage import record_revision_page_spans
from src.documents.domain.models import DocumentStatus, DocumentType


@pytest.mark.asyncio
async def test_partial_N4_keeps_source_and_run_without_promoting_to_hitl(monkeypatch):
    run_id = uuid4()
    error = bridge.N4RunIncomplete(
        run_id=run_id, status="PARTIAL", examined_windows=1, total_windows=2,
        persisted_result_windows=2, blocked_result_windows=1,
        stopped_reason="PARTIAL", source_sha256="a" * 64,
    )
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.setattr(bridge, "run_governed_n4_in_graph", AsyncMock(side_effect=error))
    monkeypatch.setattr(nodes, "_persist_node_error", AsyncMock())
    state = {"messages": [], "node_results": [], "extracted_risks": []}
    outcome = await nodes.risk_extractor_node(state)
    assert outcome["analysis_blocker_code"] == "N4_PARTIAL_RESULTS"
    assert outcome["n4_incremental_run_id"] == str(run_id)
    assert outcome["n4_incremental_source_sha256"] == "a" * 64
    assert outcome["workflow_terminated"] is True
    assert outcome["human_approval_required"] is False
    assert outcome["extracted_risks"] == []


@pytest.mark.asyncio
async def test_prior_run_reconciliation_never_overwrites_persisted_run(monkeypatch):
    error = bridge.N4RunIncomplete(
        run_id=uuid4(), status="PARTIAL", examined_windows=0, total_windows=2,
        persisted_result_windows=0, blocked_result_windows=0,
        stopped_reason="N4PriorRunReconciliationRequired", source_sha256="a" * 64,
    )
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.setattr(bridge, "run_governed_n4_in_graph", AsyncMock(side_effect=error))
    monkeypatch.setattr(nodes, "_persist_node_error", AsyncMock())
    outcome = await nodes.risk_extractor_node({
        "messages": [], "node_results": [], "extracted_risks": []
    })
    assert outcome["analysis_blocker_code"] == "N4_PRIOR_RUN_RECONCILIATION_REQUIRED"
    assert "n4_incremental_run_id" not in outcome
    assert outcome["workflow_terminated"] is True


@pytest.mark.asyncio
async def test_reprocess_post_rejects_partial_result_even_if_called_directly():
    tenant, project, document = uuid4(), uuid4(), uuid4()
    doc = SimpleNamespace(
        project_id=project, document_type=DocumentType.CONTRACT,
        document_metadata={"analysis_blocker_code": "N4_PARTIAL_RESULTS"},
        upload_status=DocumentStatus.PARSED_PENDING_ANALYSIS,
    )
    repo = SimpleNamespace(get_by_id=AsyncMock(return_value=doc))
    with pytest.raises(HTTPException) as exc:
        await reprocess_document_endpoint(
            project, document, uuid4(), tenant, repo=repo,
            pending_review_lookup=lambda *_: {},
        )
    assert exc.value.status_code == 409
    assert not hasattr(repo, "begin_processing_generation")


class _SqlResult:
    def __init__(self, *, row=None, rows=None, number=None):
        self.row = row
        self.rows = rows or []
        self.number = number

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row

    def all(self):
        return self.rows

    def scalar_one(self):
        return self.number


class _ReadOnlySession:
    def __init__(self, run_id, revision, digest):
        self.run_id, self.revision, self.digest = run_id, revision, digest
        self.calls = []

    async def execute(self, query, params):
        sql = str(query)
        self.calls.append((sql, dict(params)))
        if "SELECT r.run_id" in sql:
            return _SqlResult(row={
                "run_id": self.run_id, "status": "PARTIAL", "total_windows": 2,
                "generation": 1, "blob_hash": "a" * 64,
            })
        if "SELECT w.ordinal" in sql:
            return _SqlResult(rows=[
                {"ordinal": 0, "status": "BLOCKED", "blocked_reason": "REFERENCES_UNRESOLVED",
                 "unresolved_refs": ["Annex not supplied"], "has_result": True},
                {"ordinal": 1, "status": "EXAMINED", "blocked_reason": None,
                 "unresolved_refs": [], "has_result": True},
            ])
        if "SELECT count(*)" in sql:
            return _SqlResult(number=4)
        if "SELECT f.finding_key" in sql:
            if hasattr(self, "finding_rows"):
                return _SqlResult(rows=self.finding_rows)
            return _SqlResult(rows=[
                {"finding_key": str(uuid4()), "window_ordinal": 0,
                 "claim": {"title": "Proposed risk", "risk_reason": "Scope discrepancy",
                           "source_quote": "exact N2 quote",
                           "source_evidence_status": "EXACT_MODEL_SAFE_MATCH",
                           "clause_ref": "2.1"},
                 "source_refs": [{"source_kind": "MODEL_SAFE_PROJECTION",
                                  "document_revision_id": str(self.revision),
                                  "source_sha256": self.digest,
                                  "evidence_status": "EXACT_MODEL_SAFE_MATCH",
                                  "analysis_span": [0, 14]}]},
            ])
        raise AssertionError(f"Unexpected SQL: {sql[:120]}")


@pytest.mark.asyncio
async def test_partial_get_reads_pinned_run_and_discloses_real_coverage_only():
    tenant, project, document, run, revision = (uuid4() for _ in range(5))
    digest = "d" * 64
    session = _ReadOnlySession(run, revision, digest)
    doc = SimpleNamespace(
        project_id=project,
        document_metadata={
            "analysis_n4_run_id": str(run),
            "analysis_n4_revision_id": str(revision),
            "analysis_n4_source_sha256": digest,
        },
    )
    repo = SimpleNamespace(get_by_id=AsyncMock(return_value=doc), session=session)
    data = await read_n4_partial_findings(
        project, document, uuid4(), tenant, offset=0, limit=100, repo=repo,
    )
    assert data["status"] == "PARTIAL_UNASSESSED"
    assert data["total_findings"] == 4
    assert data["coverage"]["windows_with_result"] == 2
    assert data["coverage"]["examined"] == 1
    assert data["coverage"]["blocked"] == 1
    assert data["findings"][0]["n2_quote_status"] == "N2_EXACT_MATCH"
    assert data["findings"][0]["interpretation"] == "Scope discrepancy"
    assert data["findings"][0]["original_pdf_quote_status"] == "UNVERIFIED"
    assert data["findings"][0]["page_status"] == "PAGE_UNRESOLVED"
    assert data["findings"][0]["page_start"] is None
    assert data["findings"][0]["page_end"] is None
    assert data["approvable"] is False and data["trusted"] is False
    assert len(session.calls) == 4
    assert "dr.valid_to IS NULL" in session.calls[0][0]
    assert "r.source_sha256 = :digest" in session.calls[0][0]
    assert all(verb not in sql.upper() for sql, _ in session.calls
               for verb in ("INSERT INTO ", "UPDATE PUBLIC.", "DELETE FROM "))
    assert all(p["tenant"] == str(tenant) and p["run"] == str(run)
               for sql, p in session.calls if "SELECT r.run_id" not in sql)


@pytest.mark.asyncio
async def test_partial_get_rejects_foreign_project_without_querying_ledger():
    tenant, project, document = uuid4(), uuid4(), uuid4()
    session = SimpleNamespace(execute=AsyncMock())
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=SimpleNamespace(
            project_id=uuid4(), document_metadata={})),
        session=session,
    )
    with pytest.raises(HTTPException) as exc:
        await read_n4_partial_findings(
            project, document, uuid4(), tenant, offset=0, limit=100, repo=repo,
        )
    assert exc.value.status_code == 404
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("case", "expected"), [
    ("single", (2, 2)), ("cross_page", (1, 2)),
    ("ambiguous", (None, None)), ("bad_anchor", (None, None)),
    ("foreign_ref", (None, None)), ("wrong_digest", (None, None)),
    ("stale_blob", (None, None)), ("missing_map", (None, None)),
    ("malformed_map", (None, None)), ("unsafe_page", (None, None)),
    ("supporting_only", (None, None)),
])
async def test_n4_findings_physical_pages_are_bound_to_source_and_revision(case, expected):
    tenant, project, document, run, revision = (uuid4() for _ in range(5))
    blocks = [
        {"text": "The contractor must deliver all equipment.", "page": 1},
        {"text": "Payment is due thirty days after acceptance.", "page": 2},
    ]
    if case == "ambiguous":
        blocks[0]["text"] = blocks[1]["text"]
    source = "\n\n".join(b["text"] for b in blocks)
    quote = blocks[1]["text"] if case != "cross_page" else source
    source_digest = sha256(source.encode()).hexdigest()
    digest = "d" * 64 if case == "wrong_digest" else source_digest
    metadata = {
        "analysis_n4_run_id": str(run), "analysis_n4_revision_id": str(revision),
        "analysis_n4_source_sha256": digest, "parsed_text": source,
        "parsed_text_revision_id": str(revision),
        "n12_parsed_text_sha256_by_revision": {str(revision): source_digest},
        "document_coverage_by_revision": {str(revision): {
            "revision_id": str(revision), "blob_hash": "a" * 64,
            "origin": "pdf_file_parser", "status": "UNVERIFIED",
        }},
    }
    record_revision_page_spans(
        metadata, parsed_text=source, revision_id=revision, blob_hash="a" * 64,
        parsed_payload={
            "file_format": ".pdf", "text_blocks": blocks,
            "document_coverage": {
                "origin": "pdf_file_parser",
                "source_inventory": {"inspection_available": True, "source_pages": 2},
                "page_analysis": [
                    {"page": 1, "status": "NATIVE_TEXT"},
                    {"page": 2, "status": "SPARSE_OCR_FAILED" if case == "unsafe_page" else "NATIVE_TEXT"},
                ],
            },
        },
    )
    if case == "missing_map":
        del metadata["parsed_text_page_spans_by_revision"]
    elif case == "stale_blob":
        metadata["parsed_text_page_spans_by_revision"][str(revision)]["blob_hash"] = "b" * 64
    elif case == "malformed_map":
        metadata["parsed_text_page_spans_by_revision"][str(revision)]["spans"][1]["start_offset"] = 1

    start = source.rfind(quote)
    ref = {
        "source_kind": "MODEL_SAFE_PROJECTION", "document_revision_id": str(revision),
        "source_sha256": digest, "evidence_status": "EXACT_MODEL_SAFE_MATCH",
        "analysis_span": [start, start + len(quote)],
    }
    if case == "ambiguous":
        del ref["analysis_span"]
    elif case == "bad_anchor":
        ref["analysis_span"] = [0, len(quote)]
    elif case == "foreign_ref":
        ref["document_revision_id"] = str(uuid4())
    refs = [ref]
    claim = {"title": "Synthetic risk", "risk_reason": "Synthetic interpretation",
             "source_quote": quote, "source_evidence_status": "EXACT_MODEL_SAFE_MATCH"}
    if case == "supporting_only":
        claim["supporting_quotes"] = [quote]
        refs = [ref | {"analysis_span": [0, len(quote)]}, ref]
    session = _ReadOnlySession(run, revision, digest)
    session.finding_rows = [{"finding_key": str(uuid4()), "window_ordinal": 0,
                             "claim": claim, "source_refs": refs}]
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=SimpleNamespace(project_id=project, document_metadata=metadata)),
        session=session,
    )
    data = await read_n4_partial_findings(
        project, document, uuid4(), tenant, offset=0, limit=100, repo=repo,
    )
    finding = data["findings"][0]
    assert (finding["page_start"], finding["page_end"]) == expected
    assert finding["page_status"] == ("PAGE_LOCATED" if expected[0] else "PAGE_UNRESOLVED")
    assert finding["original_pdf_quote_status"] == "UNVERIFIED"
    assert data["original_pdf_coverage"] == "UNVERIFIED"
    assert data["trusted"] is False


_SEVERITY_CASES = [
    *[(value, value, "PROPOSED_UNVALIDATED") for value in ("CRITICAL", "HIGH", "MEDIUM", "LOW")],
    ("<missing>", None, "UNASSESSED"),
    (None, None, "UNASSESSED"),
    ("high", None, "UNASSESSED"),
    (" HIGH", None, "UNASSESSED"),
    ("SEVERE", None, "UNASSESSED"),
    ("", None, "UNASSESSED"),
    (3, None, "UNASSESSED"),
    (True, None, "UNASSESSED"),
    (["HIGH"], None, "UNASSESSED"),
    ({"value": "HIGH"}, None, "UNASSESSED"),
]


def test_proposed_severity_vocabulary_is_the_record_window_findings_enum():
    from src.analysis.domain.n4_failure_kinds import N4_SEVERITIES
    from src.analysis.domain.n4_window_tool import RECORD_WINDOW_FINDINGS_TOOL

    item = RECORD_WINDOW_FINDINGS_TOOL["input_schema"]["properties"]["findings"]["items"]
    assert tuple(item["properties"]["severity_proposed"]["enum"]) == N4_SEVERITIES


@pytest.mark.parametrize(("stored", "expected", "status"), _SEVERITY_CASES)
def test_proposed_severity_projection_is_strict(stored, expected, status):
    from src.analysis.domain.n4_failure_kinds import n4_proposed_severity

    claim = {} if stored == "<missing>" else {"severity_proposed": stored}
    assert n4_proposed_severity(claim) == (expected, status)
    assert n4_proposed_severity(None) == (None, "UNASSESSED")
    assert n4_proposed_severity(["HIGH"]) == (None, "UNASSESSED")


@pytest.mark.asyncio
@pytest.mark.parametrize("approvable", [False, True])
@pytest.mark.parametrize(("stored", "expected", "status"), _SEVERITY_CASES)
async def test_n4_findings_expose_proposed_severity_as_unvalidated_only(
    monkeypatch, stored, expected, status, approvable,
):
    from src.analysis.adapters.persistence import n4_approval

    gate = AsyncMock(return_value=approvable)
    monkeypatch.setattr(n4_approval, "n4_approvable", gate)
    tenant, project, document, run, revision = (uuid4() for _ in range(5))
    digest = "d" * 64
    session = _ReadOnlySession(run, revision, digest)
    claim = {"title": "Proposed risk", "risk_reason": "Scope discrepancy",
             "source_quote": "exact N2 quote",
             "source_evidence_status": "EXACT_MODEL_SAFE_MATCH"}
    if stored != "<missing>":
        claim["severity_proposed"] = stored
    session.finding_rows = [{
        "finding_key": str(uuid4()), "window_ordinal": 0, "claim": claim,
        "source_refs": [{"source_kind": "MODEL_SAFE_PROJECTION",
                         "document_revision_id": str(revision),
                         "source_sha256": digest,
                         "evidence_status": "EXACT_MODEL_SAFE_MATCH",
                         "analysis_span": [0, 14]}],
    }]
    doc = SimpleNamespace(project_id=project, document_metadata={
        "analysis_n4_run_id": str(run),
        "analysis_n4_revision_id": str(revision),
        "analysis_n4_source_sha256": digest,
    })
    repo = SimpleNamespace(get_by_id=AsyncMock(return_value=doc), session=session)
    data = await read_n4_partial_findings(
        project, document, uuid4(), tenant, offset=0, limit=100, repo=repo,
    )
    finding = data["findings"][0]
    assert finding["severity_proposed"] == expected
    assert finding["severity_status"] == status
    # The validated severity, approvability and trust are independent of the proposal.
    assert finding["severity"] == "UNASSESSED"
    assert finding["review_state"] == "PROPOSED"
    assert finding["approvable"] is approvable
    assert data["approvable"] is approvable
    assert data["trusted"] is False
    assert data["n12_status"] == "UNASSESSED"
    gate.assert_awaited_once()
    assert "severity" not in str(gate.await_args)
    assert len(session.calls) == 4
    assert all(verb not in sql.upper() for sql, _ in session.calls
               for verb in ("INSERT INTO ", "UPDATE PUBLIC.", "DELETE FROM "))
