"""Negative controls for source-bound P1 advisories and native header currency."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from src.coherence.cross_document.triad import (
    MILESTONE_RULE,
    RELATIVE_RULE,
    SCOPE_RULE,
    assess_triad_advisories,
)
from src.coherence.models import Clause
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser


def clause(text: str, **extra) -> Clause:
    return Clause(
        id="contract-clause",
        text=text,
        data={
            "source": "contract_ingestion_deterministic",
            "source_document_type": "contract",
            "document_id": "contract",
            "evidence_location": {"revision_id": "r1"},
            **extra,
        },
    )


def rows(family, values, coverage="COMPLETE"):
    return [
        {
            "family": family,
            "document_id": family,
            "revision_id": "r2",
            "blob_hash": "a" * 64,
            "source_locator": f"Sheet!{i + 2}",
            "payload": p,
            "coverage": {
                "state": "SOURCE_OBSERVED",
                "parser_coverage": coverage,
                "units": len(values),
            },
        }
        for i, p in enumerate(values)
    ]


def schedule(*, present=False, coverage="COMPLETE"):
    items = [
        {
            "kind": "activity",
            "task": "Notice to Proceed",
            "start_date": "2027-01-01",
            "end_date": "2027-01-01",
        },
        {
            "kind": "activity",
            "task": "Handover",
            "start_date": "2027-01-02",
            "end_date": "2027-01-31",
        },
    ]
    if present:
        items[1]["source_milestone_id"] = "M-2"
    return rows("schedule", items, coverage)


FINISH = {
    "date": "2027-01-31",
    "document_id": "schedule",
    "revision_id": "r2",
    "source_locator": "Sheet!3",
    "unassessed_rows": 0,
    "basis": "SOURCE_OBSERVED_NOT_APPROVED_BASELINE",
}


def test_relative_deadline_is_conditional_and_bound_to_two_real_rows():
    c = clause("The Contractor shall complete the Works within 20 days from the Commencement Date.")
    [item] = assess_triad_advisories([c], {"schedule": schedule()}, FINISH)
    assert item.rule_id == RELATIVE_RULE and item.delta == 10
    assert item.evidence["relative_duration"]["start_basis"] == "SUBMITTED_COMMENCEMENT"
    assert item.evidence["source_quote"] in c.text
    assert {r["source_locator"] for r in item.evidence["sources"]} == {"Sheet!2", "Sheet!3"}


@pytest.mark.parametrize(
    "text",
    [
        "Payment shall be made within 20 days from the Commencement Date.",
        "The Contractor shall complete the Works within 20 working days from the Commencement Date.",
        "The Contractor shall complete the Works within 40 days from the Commencement Date.",
    ],
)
def test_relative_deadline_does_not_infer_notice_or_working_days_or_on_time(text):
    assert not assess_triad_advisories([clause(text)], {"schedule": schedule()}, FINISH)


def test_relative_deadline_without_explicit_commencement_or_with_partial_source_is_unassessed():
    c = clause("The Contractor shall complete the Works within 20 days from the Commencement Date.")
    ss = schedule()
    ss[0]["payload"]["task"] = "First activity"
    assert not assess_triad_advisories([c], {"schedule": ss}, FINISH)
    assert not assess_triad_advisories([c], {"schedule": schedule(coverage="PARTIAL")}, FINISH)


def test_explicit_scope_exclusion_not_a_general_scope_or_keyword_match():
    budget = rows(
        "budget",
        [
            {"kind": "line_item", "item": "Equipment rental"},
            {"kind": "line_item", "item": "Operation & Maintenance year 1"},
            {"kind": "declared_total", "item": "Operation & Maintenance"},
        ],
    )
    c = clause(
        "Scope includes Equipment rental. The following are excluded from the Works: (a) operation and maintenance after handover."
    )
    [item] = assess_triad_advisories([c], {"budget": budget}, None)
    assert item.rule_id == SCOPE_RULE
    assert item.evidence["source_quote"] in c.text
    assert "after handover" in item.evidence["source_quote"]
    assert item.evidence["sources"][0]["source_locator"] == "Sheet!3"


def test_milestone_absence_requires_full_scope_and_obligation_not_payment_reference():
    c = clause("Hito M-2. El contratista deberá obtener la autorización de energización.")
    [item] = assess_triad_advisories([c], {"schedule": schedule()}, FINISH)
    assert item.rule_id == MILESTONE_RULE
    assert item.evidence["source_quote"] in c.text
    assert not assess_triad_advisories([c], {"schedule": schedule(present=True)}, FINISH)
    assert not assess_triad_advisories([c], {"schedule": schedule(coverage="PARTIAL")}, FINISH)
    paid = clause("Milestone M2 shall be paid only against an advance payment guarantee.")
    assert not assess_triad_advisories([paid], {"schedule": schedule()}, FINISH)
    ss = schedule()
    ss[1]["payload"]["task"] = "Autorización de energización"
    assert not assess_triad_advisories([c], {"schedule": ss}, FINISH)


def test_caller_supplied_or_unbound_contract_text_never_authorizes_advisories():
    c = Clause(
        id="synthetic",
        text="Hito M-2. El contratista deberá obtener la autorización de energización.",
    )
    assert not assess_triad_advisories([c], {"schedule": schedule()}, FINISH)


def _budget_file(tmp_path: Path, price_header: str, total_header: str, row_currency=None):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Description", "Qty", price_header, total_header, "Currency"])
    sheet.append(["Works", 2, 100, 200, row_currency])
    sheet.append(["Grand total", None, None, 200, row_currency])
    path = tmp_path / "source.xlsx"
    book.save(path)
    book.close()
    return path


@pytest.mark.asyncio
async def test_literal_monetary_headers_supply_currency_without_rewriting_source(tmp_path):
    path = _budget_file(tmp_path, "Unit price (EUR)", "Total (EUR)")
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert result.currencies == {"EUR"}
    assert result.stated_total == 200
    assert result[0]["currency"] == "EUR"
    assert result.declared_total_rows[0]["currency"] == "EUR"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers,row_currency",
    [
        (("Unit price (EUR)", "Total (USD)"), None),
        (("Unit price (EUR)", "Total (EUR)"), "USD"),
    ],
)
async def test_conflicting_currency_warns_and_never_rejects_the_file(tmp_path, headers, row_currency):
    """Plan decision: mixed currencies WARN. The file is never rejected, the mix is flagged and the declared
    aggregate is marked not comparable (no single currency is invented for it); the line data is preserved."""
    path = _budget_file(tmp_path, *headers, row_currency=row_currency)
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)  # must NOT raise ExcelParsingError
    assert {"EUR", "USD"} <= set(result.currencies)  # both currencies are surfaced, none silently dropped
    assert len(result) == 1  # line data preserved
    assert result[0]["item"] == "Works"
    assert result[0]["total"] == 200
    [declared] = result.declared_total_rows
    assert declared["warnings"] == ["mixed_budget_currencies"]  # the mix is flagged
    assert declared["currency"] is None  # the aggregate is NOT comparable across currencies
    assert result.stated_total is None  # and it is never used as a comparable stated total


def test_relative_deadline_uses_explicit_start_and_binds_both_contract_clauses():
    start = clause("The Commencement Date shall be 2027-01-01.").model_copy(update={"id": "start"})
    duration = clause(
        "The Contractor shall complete the Works within 20 days from the Commencement Date."
    )
    [item] = assess_triad_advisories([start, duration], {"schedule": schedule()}, FINISH)
    assert item.evidence["relative_duration"]["start_basis"] == "EXPLICIT_CONTRACT_DATE"
    assert item.source_clause_id == "contract-clause|start"
    assert item.delta == 10
    other = start.model_copy(update={"data": {**start.data, "document_id": "different-contract"}})
    assert not assess_triad_advisories([other, duration], {"schedule": schedule()}, FINISH)


def test_partial_or_mixed_sources_cannot_resolve_prior_advisories():
    from src.coherence.cross_document.triad import triad_sources_complete

    c = clause("Hito M-2. El contratista deberá obtener la autorización de energización.")
    budget = rows("budget", [{"kind": "line_item", "item": "Equipment rental"}])
    assert triad_sources_complete([c], {"budget": budget, "schedule": schedule()})
    assert not triad_sources_complete(
        [c], {"budget": budget, "schedule": schedule(coverage="PARTIAL")}
    )
    assert not triad_sources_complete([c], {"budget": budget})


@pytest.mark.asyncio
async def test_unemitted_triad_advisories_remain_open_after_contract_selection_shrinks():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from src.coherence.graph.nodes import _provisional_deviation_alert
    from src.coherence.services.alerts.generator import (
        FINGERPRINT_VERSION,
        AlertGeneratorService,
    )
    from src.shared_kernel.enums import AlertStatus

    retained = clause("The Works include equipment rental.").model_copy(update={"id": "retained"})
    full = [
        retained,
        clause(
            "The following are excluded from the Works: (a) operation and maintenance after handover."
        ).model_copy(update={"id": "scope"}),
        clause(
            "Hito M-2. El contratista deberá obtener la autorización de energización."
        ).model_copy(update={"id": "milestone"}),
        clause(
            "The Contractor shall complete the Works within 20 days from the Commencement Date."
        ).model_copy(update={"id": "duration"}),
    ]
    sources = {
        "budget": rows("budget", [{"kind": "line_item", "item": "Operation & Maintenance year 1"}]),
        "schedule": schedule(),
    }
    # The same contract revision and the same complete spreadsheets are observed
    # twice. Only the bounded selection of contract clauses changes.
    first = assess_triad_advisories(full, sources, FINISH)
    emitted = [_provisional_deviation_alert(item, full) for item in first]
    assert {a.rule_id for a in emitted} == {SCOPE_RULE, MILESTONE_RULE, "ADV-SCHDEAD-PROVISIONAL"}
    assert assess_triad_advisories([retained], sources, FINISH) == []

    def open_record(rule_id, fingerprint=None, claim=None):
        key = fingerprint or rule_id
        return SimpleNamespace(
            id=uuid4(),
            rule_id=rule_id,
            status=AlertStatus.OPEN,
            resolved_at=None,
            resolution_notes=None,
            alert_metadata={
                "fingerprint": key,
                "fingerprint_version": FINGERPRINT_VERSION,
                "finding_key": key,
                "identity_schema_version": FINGERPRINT_VERSION,
                "identity_quality": "strong",
                "source": "coherence_evaluate",
                "detection_evidence": {"claim": claim},
            },
        )

    prior = [open_record(a.rule_id, claim=a.evidence.claim) for a in emitted]
    # The shared schedule ID must fail closed if its provenance is ambiguous.
    prior.append(open_record("ADV-SCHDEAD-PROVISIONAL", fingerprint="unknown-schedule"))
    # A specific alert can be resolved only by positive evidence of a trusted
    # corrected revision. Neither its rule ID nor its message grants authority.
    corrected = open_record("ADV-SCHDEAD-PROVISIONAL", fingerprint="corrected-schedule")
    unrelated = open_record("DET-SCP-DELIVERABLES")
    repository = SimpleNamespace(
        list_for_project=AsyncMock(
            return_value=SimpleNamespace(items=[*prior, corrected, unrelated], has_more=False)
        ),
        update=AsyncMock(),
        commit=AsyncMock(),
    )
    # Other guards (score, schedule and document checks) may permit resolution.
    # This still cannot establish that an omitted contractual obligation is fixed.
    await AlertGeneratorService(repository).process_violations(
        project_id=uuid4(),
        violations=[],
        auto_resolve=True,
        resolved_deadline_alert_ids=frozenset({corrected.id}),
    )

    assert all(record.status == AlertStatus.OPEN for record in prior)
    assert all(record.resolved_at is None and record.resolution_notes is None for record in prior)
    assert unrelated.status == AlertStatus.RESOLVED
    assert corrected.status == AlertStatus.RESOLVED
    assert repository.update.await_count == 2
    repository.update.assert_any_await(corrected)
    repository.update.assert_any_await(unrelated)


def test_advisories_carry_typed_facts_for_the_ui_without_parsing_the_message():
    from src.coherence.graph.nodes import _provisional_deviation_alert

    c = clause("The Contractor shall complete the Works within 20 days from the Commencement Date.")
    [deadline] = assess_triad_advisories([c], {"schedule": schedule()}, FINISH)
    facts = _provisional_deviation_alert(deadline, [c]).evidence.facts
    assert facts == {
        "kind": "DEADLINE",
        "contract_deadline": "2027-01-21",
        "schedule_end": "2027-01-31",
        "days_late": 10,
        "duration_days": 20,
        "start": "2027-01-01",
        "start_basis": "SUBMITTED_COMMENCEMENT",
    }

    budget = rows("budget", [{"kind": "line_item", "item": "Operation & Maintenance year 1"}])
    scope = clause("The following are excluded from the Works: (a) operation and maintenance after handover.")
    [item] = assess_triad_advisories([scope], {"budget": budget}, None)
    assert _provisional_deviation_alert(item, [scope]).evidence.facts == {
        "kind": "SCOPE",
        "item": "Operation & Maintenance year 1",
    }

    m = clause("Hito M-2. El contratista deberá obtener la autorización de energización.")
    [ms] = assess_triad_advisories([m], {"schedule": schedule()}, FINISH)
    assert _provisional_deviation_alert(ms, [m]).evidence.facts == {"kind": "MILESTONE", "milestone": "M-2"}


def test_amount_finding_carries_typed_totals_and_reaches_the_alert_response():
    from uuid import uuid4

    from src.alerts.application.mappers import AlertMapper
    from src.alerts.domain.enums import AlertStatus, ApprovalStatus
    from src.alerts.domain.models import Alert
    from src.coherence.cross_document.findings import CrossDocFinding
    from src.coherence.cross_document.signal_adapter import to_finding_signal
    from src.coherence.graph.nodes import _signal_to_alert
    from src.coherence.router import _coherence_alert_to_create

    finding = CrossDocFinding(
        rule_id="DET-CRS-NEGMARGIN",
        category="BUDGET",
        left_key="budget_total",
        left_value=15_350_000.0,
        right_key="contract_total",
        right_value=14_800_000.0,
        delta=550_000.0,
        direction="exceeds",
        materiality_ratio=0.037,
        summary="budget_total (15,350,000) exceeds contract_total (14,800,000) by 3.7%",
        evidence={"currency": "EUR"},
    )
    alert = _signal_to_alert(to_finding_signal(finding))
    assert alert.evidence.facts == {
        "kind": "AMOUNT",
        "contract_total": 14_800_000.0,
        "budget_total": 15_350_000.0,
        "delta": 550_000.0,
        "currency": "EUR",
        "materiality_ratio": 0.037,
    }
    create = _coherence_alert_to_create(
        project_id=uuid4(), alert=alert, clauses=[], persisted_clause_documents={}
    )
    assert create.alert_metadata["coherence_facts"]["kind"] == "AMOUNT"
    domain = Alert(
        id=uuid4(),
        project_id=create.project_id,
        severity=create.severity,
        category=create.category,
        status=AlertStatus.OPEN,
        approval_status=ApprovalStatus.PENDING,
        rule_id=create.rule_id,
        title=create.title,
        description=create.description,
        alert_metadata=create.alert_metadata,
    )
    response = AlertMapper.to_response(domain, uuid4())
    assert response.coherence_facts is not None and response.coherence_facts["budget_total"] == 15_350_000.0
