"""Deterministic N4 proposals for the committed Nightly E2E contracts only.

This adapter is deliberately separate from the public P0b fixture.  It does
not model-assess a document: it recognises only the source-bound Triplet and
PJ-01 contract texts committed under ``apps/web/src/tests/e2e/test-data``.
The graph caller must additionally require ``ENVIRONMENT=test``, AI mock mode
and its explicit Nightly opt-in before this module is imported.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.analysis.domain.risk_provenance import VERIFIED, classify_quote


def _normalise(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True)
class _NightlyFixture:
    fixture_id: str
    blob_sha256: str
    markers: tuple[str, ...]
    source_quote: str
    title: str
    clause_ref: str


_FIXTURES: tuple[_NightlyFixture, ...] = (
    _NightlyFixture(
        fixture_id="triplet-contract-v1",
        blob_sha256="5d85acdfc54601e174383361acbb5ef4126a9d1a0b181d3bebeeb82371ff7c4a",
        markers=(
            "CONTRATO DE EJECUCIÓN DE OBRA",
            "Precio. El precio del contrato asciende a 1.000.000 euros.",
            "Plazo. La fecha de finalización de las obras será el 30 de junio de 2027.",
            "Penalizaciones. El retraso en la entrega se penalizará con un 0,1% diario del precio del contrato.",
        ),
        source_quote="Penalizaciones. El retraso en la entrega se penalizará con un 0,1% diario del precio del contrato.",
        title="CI fixture: triplet delivery-delay penalty",
        clause_ref="Penalizaciones",
    ),
    _NightlyFixture(
        fixture_id="pj01-contract-a-v1",
        blob_sha256="6b43ed21751bc768d8159097f0e085772ae952792537be520f6f4b8c0ba13062",
        markers=(
            "SAMPLE CONSTRUCTION CONTRACT (PJ-01 CONTRACT A)",
            "The total contract price is 2,400,000.00 EUR",
            "31/12/2025, in accordance with the approved programme.",
        ),
        source_quote="A retention of 5% shall be withheld from each payment and released upon issue of the Final Completion Certificate.",
        title="CI fixture: PJ-01 contract retention",
        clause_ref="2.3",
    ),
    _NightlyFixture(
        fixture_id="pj01-contract-b-v1",
        blob_sha256="82af9d0d1786fd4090a507df7a5fde7bf5e2d90899ffa80b7aefed070b972bb6",
        markers=(
            "SAMPLE CONSTRUCTION CONTRACT (PJ-01 CONTRACT A)",
            "The total contract price is 2,650,000.00 EUR",
            "31/03/2026, in accordance with the approved programme.",
        ),
        source_quote="A retention of 5% shall be withheld from each payment and released upon issue of the Final Completion Certificate.",
        title="CI fixture: PJ-01 contract retention",
        clause_ref="2.3",
    ),
)


def proposed_nightly_fixture_risks(
    document_text: str,
    *,
    document_type: str | None,
    source_blob_sha256: str | None,
) -> list[dict[str, str]]:
    """Return one verified proposal for a known Nightly contract, otherwise none.

    The document type, server-pinned blob hash and all fixture markers are
    required.  A similar, altered or non-contract input therefore remains
    fail-closed in mock mode.
    """
    if document_type != "contract":
        return []
    source = _normalise(document_text)
    for fixture in _FIXTURES:
        if (
            source_blob_sha256 != fixture.blob_sha256
            or not all(_normalise(marker) in source for marker in fixture.markers)
        ):
            continue
        quote, provenance = classify_quote(fixture.source_quote, document_text)
        if provenance != VERIFIED or quote is None:
            return []
        return [{
            "title": fixture.title,
            "description": (
                f"Synthetic {fixture.fixture_id} proposal; "
                "NOT an AI-assessed finding."
            ),
            "category": "schedule",
            "severity_proposed": "HIGH",
            "severity_status": "PROPOSED_UNVALIDATED",
            "clause_ref": fixture.clause_ref,
            "source_quote": quote,
        }]
    return []
