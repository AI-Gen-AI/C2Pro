from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

"""Test-only rehearsal fixture: does not represent genuine N4 AI output."""
from tests.e2e_seed.nightly_synthetic_n4 import proposed_nightly_fixture_risks
from tests.e2e_seed.p0b_synthetic_n4 import proposed_fixture_risks


def test_fixture_matches_only_exact_public_contract_source() -> None:
    sample = (
        "SAMPLE CONSTRUCTION CONTRACT\n"
        "The total contract price is EUR 2,400,000 and is fixed.\n"
        "Liquidated damages of EUR 3,000 per calendar day shall apply."
    )
    proposal = proposed_fixture_risks(sample)
    assert len(proposal) == 1
    assert proposal[0]["source_quote"] in sample
    assert proposed_fixture_risks(sample.replace("3,000", "2,000")) == []
    assert proposed_fixture_risks("PRIVATE CONTRACT with unknown material") == []


def test_nightly_fixture_matches_only_committed_triplet_and_pj01_contract_sources() -> None:
    triplet_contract = (
        "CONTRATO DE EJECUCIÓN DE OBRA\n"
        "Precio. El precio del contrato asciende a 1.000.000 euros.\n"
        "Plazo. La fecha de finalización de las obras será el 30 de junio de 2027.\n"
        "Penalizaciones. El retraso en la entrega se penalizará con un 0,1% diario del precio del contrato."
    )
    pj01_contract_a = (
        "SAMPLE CONSTRUCTION CONTRACT (PJ-01 CONTRACT A)\n"
        "2.1 The total contract price is 2,400,000.00 EUR (two million four hundred thousand euros), fixed and not\n"
        "subject to revision.\n"
        "2.3 A retention of 5% shall be withheld from each payment and released upon issue of the Final Completion\n"
        "Certificate.\n"
        "3.1 The Works shall commence on 01/06/2025 and shall achieve Practical Completion no later than\n"
        "31/12/2025, in accordance with the approved programme."
    )
    pj01_contract_b = pj01_contract_a.replace(
        "2,400,000.00", "2,650,000.00",
    ).replace("31/12/2025", "31/03/2026")

    assert len(proposed_nightly_fixture_risks(
        triplet_contract, document_type="contract",
        source_blob_sha256="5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
    )) == 1
    assert len(proposed_nightly_fixture_risks(
        pj01_contract_a, document_type="contract",
        source_blob_sha256="1fe1b2c340a2212ce2ba278bb0228f1bc930c1f002e0ea0f55e27bc4b47a8606",
    )) == 1
    assert len(proposed_nightly_fixture_risks(
        pj01_contract_b, document_type="contract",
        source_blob_sha256="8891661fd0aedf8f8f4e893dea3a7bc53ad5f3de8bbddfe472675b92486f6c02",
    )) == 1
    assert proposed_nightly_fixture_risks(
        triplet_contract.replace("1.000.000", "900.000"), document_type="contract",
        source_blob_sha256="5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
    ) == []
    assert proposed_nightly_fixture_risks(
        pj01_contract_a.replace("contract price", "contract value"), document_type="contract",
        source_blob_sha256="1fe1b2c340a2212ce2ba278bb0228f1bc930c1f002e0ea0f55e27bc4b47a8606",
    ) == []
    assert proposed_nightly_fixture_risks(
        triplet_contract, document_type="technical_spec",
        source_blob_sha256="5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
    ) == []
    assert proposed_nightly_fixture_risks(
        triplet_contract, document_type="contract", source_blob_sha256=None,
    ) == []


def test_nightly_fixture_allowlist_hashes_bind_the_committed_files() -> None:
    fixture_root = Path(__file__).resolve().parents[4] / "web/src/tests/e2e/test-data"
    expected = {
        "triplet/triplet-contract.docx": "5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
        "pj01/contract-a.pdf": "1fe1b2c340a2212ce2ba278bb0228f1bc930c1f002e0ea0f55e27bc4b47a8606",
        "pj01/contract-b.pdf": "8891661fd0aedf8f8f4e893dea3a7bc53ad5f3de8bbddfe472675b92486f6c02",
    }
    for relative_path, expected_sha256 in expected.items():
        assert sha256((fixture_root / relative_path).read_bytes()).hexdigest() == expected_sha256


@pytest.mark.asyncio
async def test_explicit_test_fixture_passes_source_verification_without_model_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fitz

    from src.analysis.adapters.graph.nodes import risk_extractor_node

    pdf = (
        Path(__file__).resolve().parents[4]
        / "web/src/tests/e2e/test-data/sample-contract.pdf"
    )
    with fitz.open(pdf) as doc:
        public_text = "\n".join(page.get_text() for page in doc)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("C2PRO_AI_MOCK", "1")
    monkeypatch.setenv("C2PRO_P0B_SYNTHETIC_N4_FIXTURE", "1")
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "0")
    state: dict[str, Any] = {
        "document_text": public_text,
        "anonymized_text": public_text,
        "messages": [],
        "node_results": [],
        "doc_type": "contract",
    }
    outcome = await risk_extractor_node(state)
    assert len(outcome["extracted_risks"]) == 1
    assert outcome["extracted_risks"][0]["source_quote_status"] == "VERIFIED"
    assert outcome["human_approval_required"] is True
    assert outcome["confidence_score"] is None
    assert outcome["risk_extraction_outcome"] == "SYNTHETIC_CI_NOT_MODEL_ASSESSED"

    # Without the opt-in, exactly the same source must fail closed.
    monkeypatch.delenv("C2PRO_P0B_SYNTHETIC_N4_FIXTURE")
    without_opt_in = await risk_extractor_node({
        "document_text": public_text, "anonymized_text": public_text,
        "messages": [], "node_results": [], "doc_type": "contract",
    })
    assert without_opt_in["workflow_terminated"] is True
    assert without_opt_in["extracted_risks"] == []


@pytest.mark.asyncio
async def test_nightly_fixture_never_operates_outside_test_or_for_unknown_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.analysis.adapters.graph.nodes import risk_extractor_node

    source = (
        "CONTRATO DE EJECUCIÓN DE OBRA\n"
        "Precio. El precio del contrato asciende a 1.000.000 euros.\n"
        "Plazo. La fecha de finalización de las obras será el 30 de junio de 2027.\n"
        "Penalizaciones. El retraso en la entrega se penalizará con un 0,1% diario del precio del contrato."
    )
    state: dict[str, Any] = {
        "document_text": source, "anonymized_text": source,
        "messages": [], "node_results": [], "doc_type": "contract",
        "n4_source_identity": {
            "blob_hash": "5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
        },
    }
    monkeypatch.setenv("C2PRO_AI_MOCK", "1")
    monkeypatch.setenv("C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE", "1")

    monkeypatch.setenv("ENVIRONMENT", "development")
    outside_test = await risk_extractor_node(dict(state, messages=[], node_results=[]))
    assert outside_test["workflow_terminated"] is True
    assert outside_test["extracted_risks"] == []

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE")
    without_opt_in = await risk_extractor_node(dict(state, messages=[], node_results=[]))
    assert without_opt_in["workflow_terminated"] is True
    assert without_opt_in["extracted_risks"] == []

    monkeypatch.setenv("C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE", "1")
    enabled = await risk_extractor_node(dict(state, messages=[], node_results=[]))
    assert len(enabled["extracted_risks"]) == 1
    assert enabled["extracted_risks"][0]["severity"] is None
    assert enabled["extracted_risks"][0]["severity_proposed"] == "HIGH"
    assert enabled["extracted_risks"][0]["severity_status"] == "PROPOSED_UNVALIDATED"
    assert enabled["human_approval_required"] is True
    assert enabled["confidence_score"] is None
    assert enabled["risk_extraction_outcome"] == "SYNTHETIC_CI_NOT_MODEL_ASSESSED"

    unknown = await risk_extractor_node({
        **state,
        "document_text": "unknown test contract",
        "anonymized_text": "unknown test contract",
        "messages": [], "node_results": [],
    })
    assert unknown["workflow_terminated"] is True
    assert unknown["extracted_risks"] == []
