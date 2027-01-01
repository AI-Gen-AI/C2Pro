#!/usr/bin/env python3
"""OCR-only backfill for one exact PDF revision. Dry-run by default.

Run from apps/api with PYTHONPATH=. and C2PRO_OCR_BACKFILL_DSN explicitly
set to the authorized pilot DSN. Supply a private local copy of the exact
revision PDF. Never invokes ingestion, embeddings, N4, Celery or a model.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

import fitz
import pytesseract
from PIL import Image
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from src.documents.domain.ocr_geometry import OCR_BOXES_KEY, build_geometry, words_from_tesseract

_SELECT = text("""
SELECT d.document_metadata, r.blob_hash
FROM documents d JOIN document_revisions r ON r.document_id = d.id
WHERE d.id = :document AND d.tenant_id = :tenant AND d.project_id = :project
  AND d.file_format = '.pdf' AND r.revision_id = :revision
  AND r.tenant_id = :tenant AND r.project_id = :project AND r.valid_to IS NULL
""")
_UPDATE = text("""
UPDATE documents d SET document_metadata = CAST(:new_metadata AS jsonb)
WHERE d.id = :document AND d.tenant_id = :tenant AND d.project_id = :project
  AND d.document_metadata = CAST(:old_metadata AS jsonb)
  AND EXISTS (SELECT 1 FROM document_revisions r
              WHERE r.document_id = d.id AND r.revision_id = :revision
                AND r.tenant_id = :tenant AND r.project_id = :project
                AND r.valid_to IS NULL AND r.blob_hash = :blob_hash)
""")


def recalculate(
    pdf_bytes: bytes, metadata: dict[str, Any], revision: str, blob_hash: str, language: str,
) -> tuple[dict[str, Any], int, int]:
    """Only align fresh OCR words against the existing, unmodified OCR text."""
    if hashlib.sha256(pdf_bytes).hexdigest() != blob_hash:
        raise ValueError("PDF bytes do not match revision")
    source = metadata.get("parsed_text")
    maps = metadata.get("parsed_text_page_spans_by_revision")
    lineage = maps.get(revision) if isinstance(maps, dict) else None
    if (
        not isinstance(source, str) or metadata.get("parsed_text_revision_id") != revision
        or not isinstance(lineage, dict) or lineage.get("revision_id") != revision
        or lineage.get("blob_hash") != blob_hash or lineage.get("status") != "OBSERVED_ONLY"
        or lineage.get("parsed_text_sha256") != hashlib.sha256(source.encode()).hexdigest()
        or not isinstance(lineage.get("spans"), list)
    ):
        raise ValueError("Existing OCR text/page lineage is unavailable or stale")
    blocks: dict[int, list[dict[str, Any]]] = {}
    expected = 0
    seen: set[int] = set()
    with fitz.open(stream=pdf_bytes, filetype="pdf") as pdf:
        if pdf.page_count != lineage.get("source_pages"):
            raise ValueError("Physical page count differs")
        for span in lineage["spans"]:
            if not isinstance(span, dict) or span.get("method") != "OCR":
                continue
            page, start, end, index = (span.get(k) for k in ("page", "start_offset", "end_offset", "block_index"))
            if (
                span.get("page_verified") is not True or type(page) is not int
                or not 1 <= page <= pdf.page_count or page in seen
                or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(source)
                or type(index) is not int
            ):
                raise ValueError("Invalid OCR block lineage")
            seen.add(page)
            expected += 1
            pix = pdf[page - 1].get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72))
            with Image.open(io.BytesIO(pix.tobytes("png"))) as image:
                data = pytesseract.image_to_data(image, lang=language, output_type=pytesseract.Output.DICT)
                boxes = words_from_tesseract(source[start:end], data, image.width, image.height)
            if boxes:
                blocks[index] = boxes
    entry = build_geometry(lineage, source, blocks)
    if entry is None:
        raise ValueError("No OCR page could be aligned; no write")
    # Do not downgrade any previously mapped page through a partial backfill.
    mapped = metadata.get(OCR_BOXES_KEY)
    entries = dict(mapped) if isinstance(mapped, dict) else {}
    previous = entries.get(revision)
    if isinstance(previous, dict) and all(
        previous.get(k) == entry[k] for k in ("schema", "revision_id", "blob_hash", "parsed_text_sha256")
    ) and isinstance(previous.get("pages"), dict):
        entry["pages"] = {**previous["pages"], **entry["pages"]}
    entries[revision] = entry
    return {**metadata, OCR_BOXES_KEY: entries}, len(blocks), expected


async def run(args: argparse.Namespace) -> None:
    dsn = make_url(os.environ["C2PRO_OCR_BACKFILL_DSN"])
    if dsn.get_backend_name() != "postgresql":
        raise ValueError("PostgreSQL required")
    if args.apply and (args.target != "integrated-uat" or dsn.database != args.expected_database):
        raise ValueError("Explicit pilot target and matching database required")
    engine = create_async_engine(dsn.set(drivername="postgresql+asyncpg"), hide_parameters=True)
    params = {k: getattr(args, k) for k in ("tenant", "project", "document", "revision")}
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                               {"tenant": str(args.tenant)})
            row = (await conn.execute(_SELECT, params)).one_or_none()
        if row is None:
            raise ValueError("Revision not found in exact tenant/project scope")
        old, blob_hash = row
        updated, aligned, expected = await asyncio.to_thread(
            recalculate, args.pdf.read_bytes(), old, str(args.revision), blob_hash, args.language,
        )
        if args.apply and updated != old:
            async with engine.begin() as conn:
                await conn.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                                   {"tenant": str(args.tenant)})
                result = await conn.execute(_UPDATE, {
                    **params, "blob_hash": blob_hash, "old_metadata": json.dumps(old),
                    "new_metadata": json.dumps(updated),
                })
                if result.rowcount != 1:
                    raise ValueError("Concurrent revision/metadata change; no write")
        print(json.dumps({"mode": "apply" if args.apply else "dry-run", "aligned_pages": aligned,
                          "ocr_pages": expected, "unmapped_pages": expected - aligned,
                          "changed": args.apply and updated != old, "provider_calls": 0}))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("tenant", "project", "document", "revision"):
        parser.add_argument("--" + key, required=True, type=UUID)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--language", default="spa+eng")
    parser.add_argument("--target", choices=["integrated-uat"])
    parser.add_argument("--expected-database")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
