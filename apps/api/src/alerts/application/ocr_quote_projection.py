"""Read-only OCR geometry projection for the ADR-034 alert list.

Coordinates are derived only from the exact immutable candidate's WP4 spans
and the revision-bound OCR map. No quote, artifact, decision or alert is changed.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.application.dtos import AlertResponse
from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.domain.selective_review import (
    CANDIDATE,
    marker,
    quote_fields,
    risk_hash,
)
from src.analysis.domain.selective_review import (
    alert_id as expected_alert_id,
)
from src.analysis.domain.trust import CandidateBinding, StaleCandidateError, artifact_digest
from src.documents.adapters.persistence.models import DocumentORM
from src.documents.application.page_span_lineage import read_a9_physical_page_map
from src.documents.domain.ocr_geometry import OCR_BOXES_KEY, VERIFIED, page_ranges, quote_boxes
from src.temporal.adapters.persistence.models import DocumentRevisionORM


def _attach(
    public: dict[str, Any], stored: dict[str, Any], candidate: DocumentArtifactORM,
    source: str, geometry: dict[str, Any], ranges: dict[int, tuple[int, int]],
) -> None:
    """Check exact candidate membership before copying derived rectangles."""
    raw_marker = marker(stored)
    if raw_marker is None or raw_marker.get("kind") != CANDIDATE:
        return
    ordinal = raw_marker.get("ordinal")
    risks = candidate.payload.get("extracted_risks")
    if type(ordinal) is not int or not isinstance(risks, list) or not 0 <= ordinal < len(risks):
        return
    risk = risks[ordinal]
    if not isinstance(risk, dict):
        return
    try:
        if risk_hash(risk) != raw_marker.get("finding_hash"):
            return
        expected = quote_fields(risk)
    except (StaleCandidateError, KeyError, TypeError, ValueError):
        return
    if public.get("quotes") != expected:
        return
    citations = risk.get("verification_citations")
    if not isinstance(citations, list) or len(citations) != len(expected):
        return
    projected = []
    for item, citation in zip(expected, citations, strict=True):
        boxes = quote_boxes(citation, parsed_text=source, geometry=geometry, ranges=ranges)
        projected.append({**item, **({"boxes": boxes} if boxes else {})})
    public["quotes"] = projected


async def attach_ocr_quote_boxes(
    session: AsyncSession, *, tenant_id: UUID, project_id: UUID, alerts: list[AlertResponse],
) -> None:
    scoped: dict[UUID, tuple[AlertResponse, UUID, UUID]] = {}
    for response in alerts:
        public = response.alert_metadata
        if response.tenant_id != tenant_id or response.project_id != project_id or not isinstance(public, dict):
            continue
        quotes = public.get("quotes")
        if not isinstance(quotes, list):
            continue
        # Never pass persisted/unattested boxes through the read model.
        public["quotes"] = [
            {k: v for k, v in q.items() if k != "boxes"} if isinstance(q, dict) else q
            for q in quotes
        ]
        if not any(isinstance(q, dict) and q.get("status") in VERIFIED for q in quotes):
            continue
        try:
            document = UUID(str(public.get("document_id")))
            revision = UUID(str(public.get("document_revision_id")))
        except ValueError:
            continue
        scoped[response.id] = (response, document, revision)
    if not scoped:
        return

    sources: dict[tuple[UUID, UUID], tuple[str, dict[str, Any], dict[int, tuple[int, int]]]] = {}
    for document, revision in {(doc, rev) for _, doc, rev in scoped.values()}:
        row = (await session.execute(
            select(DocumentORM.document_metadata, DocumentRevisionORM)
            .join(DocumentRevisionORM, DocumentRevisionORM.document_id == DocumentORM.id)
            .where(
                DocumentORM.id == document, DocumentORM.tenant_id == tenant_id,
                DocumentORM.project_id == project_id, DocumentORM.file_format == ".pdf",
                DocumentRevisionORM.revision_id == revision,
                DocumentRevisionORM.tenant_id == tenant_id, DocumentRevisionORM.project_id == project_id,
            )
        )).first()
        if row is None:
            continue
        metadata, rev = row
        if not isinstance(metadata, dict):
            continue
        mapped = metadata.get(OCR_BOXES_KEY)
        geometry = mapped.get(str(revision)) if isinstance(mapped, dict) else None
        source = metadata.get("parsed_text")
        if (
            not isinstance(source, str) or not isinstance(geometry, dict)
            or geometry.get("schema") != "ocr-word-boxes-v1"
            or geometry.get("revision_id") != str(revision)
            or geometry.get("blob_hash") != rev.blob_hash
        ):
            continue
        physical = read_a9_physical_page_map(metadata, parsed_text=source, revision=rev)
        if physical is None or geometry.get("parsed_text_sha256") != physical["parsed_text_sha256"]:
            continue
        ranges = page_ranges(source, physical)
        if ranges:
            sources[document, revision] = source, geometry, ranges
    if not sources:
        return

    eligible = [aid for aid, (_, doc, rev) in scoped.items() if (doc, rev) in sources]
    rows = (await session.execute(
        select(Alert.id, Alert.alert_metadata).where(
            Alert.tenant_id == tenant_id, Alert.project_id == project_id, Alert.id.in_(eligible),
        )
    )).all()
    candidates: dict[CandidateBinding, DocumentArtifactORM | None] = {}
    for aid, stored in rows:
        response, doc, rev = scoped[aid]
        if not isinstance(stored, dict):
            continue
        raw_marker = marker(stored)
        if raw_marker is None or raw_marker.get("kind") != CANDIDATE:
            continue
        binding = CandidateBinding.from_json(raw_marker.get("binding"))
        digest = raw_marker.get("finding_hash")
        if (
            binding is None or binding.document_id != doc or not isinstance(digest, str)
            or expected_alert_id(tenant_id, rev, digest) != aid
            or stored.get("document_id") != str(doc) or stored.get("document_revision_id") != str(rev)
        ):
            continue
        if binding not in candidates:
            candidate = await session.scalar(select(DocumentArtifactORM).where(
                DocumentArtifactORM.artifact_id == binding.artifact_id,
                DocumentArtifactORM.artifact_version == binding.artifact_version,
                DocumentArtifactORM.artifact_hash == binding.artifact_hash,
                DocumentArtifactORM.document_id == doc, DocumentArtifactORM.document_revision_id == rev,
                DocumentArtifactORM.tenant_id == tenant_id, DocumentArtifactORM.project_id == project_id,
            ))
            if candidate is not None and artifact_digest(candidate.payload) != binding.artifact_hash:
                candidate = None
            candidates[binding] = candidate
        candidate = candidates[binding]
        if candidate is None or candidate.document_revision_id != rev or response.alert_metadata is None:
            continue
        _attach(response.alert_metadata, stored, candidate, *sources[doc, rev])
