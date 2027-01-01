"""Read-only export of persisted WP3b results, one private JSON per run.

Manifest: a 0600 JSON list of {project_id, document_id, revision_id, ordinal}
objects for one case/experiment, inside a 0700 directory outside the checkout.
Ordinals 1-3 identify independent projects, documents and revisions. No generation.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

# Worker images may copy apps/api to /app instead of preserving the monorepo.
_APP_ROOT = Path(__file__).resolve().parents[1]
_CHECKOUT = _APP_ROOT.parent.parent if _APP_ROOT.parent.name == "apps" else _APP_ROOT
_VERIFIED = frozenset({"VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED"})
_SEVERITY = {"CRITICAL": "CRITICA", "HIGH": "ALTA", "MEDIUM": "MEDIA", "LOW": "BAJA"}


def private_root(path: Path) -> Path:
    root = path.resolve(strict=True)
    if (
        not root.is_dir() or root.is_relative_to(_CHECKOUT) or _CHECKOUT.is_relative_to(root)
        or stat.S_IMODE(root.stat().st_mode) != 0o700
        or root.stat().st_uid != os.getuid()
    ):
        raise ValueError("private output root required")
    return root


@dataclass(frozen=True)
class ExportTarget:
    project_id: UUID
    document_id: UUID
    revision_id: UUID
    ordinal: int


def read_manifest(path: Path, root: Path) -> list[ExportTarget]:
    path = path.resolve(strict=True)
    if (
        not path.is_relative_to(root) or not path.is_file()
        or stat.S_IMODE(path.stat().st_mode) != 0o600 or path.stat().st_uid != os.getuid()
    ):
        raise ValueError("private manifest required")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
        raise ValueError("one to three independent executions required")
    result = []
    fields = {"project_id", "document_id", "revision_id", "ordinal"}
    for entry in raw:
        if (
            not isinstance(entry, dict) or set(entry) != fields
            or any(not isinstance(entry[k], str) for k in fields - {"ordinal"})
            or type(entry["ordinal"]) is not int or entry["ordinal"] not in (1, 2, 3)
        ):
            raise ValueError("invalid project/document/revision/ordinal entry")
        result.append(ExportTarget(UUID(entry["project_id"]), UUID(entry["document_id"]),
                                   UUID(entry["revision_id"]), entry["ordinal"]))
    # Subsets are useful for incomplete experiments; their ordinals must
    # remain stable, never be reassigned to make a group look complete.
    for field in fields:
        if len({getattr(target, field) for target in result}) != len(result):
            raise ValueError("duplicate project/document/revision/ordinal")
    return sorted(result, key=lambda target: target.ordinal)


def _finding(row: Mapping[str, Any]) -> dict[str, Any]:
    claim = row["claim"]
    status = claim.get("cross_check_status")
    citations = claim.get("verification_citations")
    if status not in {"VERIFIED", "PARTIAL", "NOT_VERIFIED"} or not isinstance(citations, list):
        raise ValueError("WP4 verification not persisted")
    exported = []
    for citation in citations:
        quote_status = citation["status"]
        if quote_status not in _VERIFIED and quote_status != "NOT_VERIFIED":
            raise ValueError("unknown WP4 quote verification status")
        verified = quote_status in _VERIFIED
        actual = citation.get("actual_page")
        if verified and (type(actual) is not int or actual < 1):
            raise ValueError("verified quote missing real page")
        if not verified and actual is not None:
            raise ValueError("unverified quote has asserted real page")
        literal = citation["text"]
        if not isinstance(literal, str) or not literal.strip():
            raise ValueError("invalid persisted quote")
        exported.append({
            **citation, "text": literal, "verified": verified,
            "clause": citation.get("clause"), "page": actual,
        })
    count = sum(c["verified"] for c in exported)
    expected = "VERIFIED" if count and count == len(exported) else "PARTIAL" if count else "NOT_VERIFIED"
    if expected != status:
        raise ValueError("inconsistent finding verification")
    return {
        "finding_id": str(row["finding_id"]), "epc_control_id": claim["epc_control_id"],
        "finding_type": claim["finding_type"], "severity": _SEVERITY[claim["severity_proposed"]],
        "title": claim["title"], "analysis": claim["risk_reason"],
        "cross_check_status": status, "citations": exported,
        "negotiation_ask": claim.get("negotiation_ask"),
        "sections_reviewed": claim.get("sections_reviewed", []),
        "verification_warnings": claim.get("verification_warnings", []),
        "source_evidence_status": claim.get("source_evidence_status"),
        "review_status": claim.get("review_status", "PROPOSED"),
    }


def export_payload(
    *, snapshot: Mapping[str, Any], run: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]], spent_usd: Decimal, open_reservations: int,
    experiment_id: UUID, ordinal: int,
) -> dict[str, Any]:
    if (
        snapshot["schema"] != "n4_review_diagnostics/v1" or snapshot["engine"] != "review_global_v1"
        or snapshot["run_id"] != str(run["run_id"])
        or snapshot["source_sha256"] != run["source_sha256"]
    ):
        raise ValueError("diagnostic lineage mismatch")
    if Decimal(snapshot["settled_cost_usd"]) != spent_usd or snapshot["open_reservations"] != open_reservations:
        raise ValueError("ledger changed since diagnostic snapshot")
    findings = [_finding(row) for row in rows]
    if len({f["finding_id"] for f in findings}) != len(findings):
        raise ValueError("duplicate persisted finding")
    if snapshot["diagnostics"]["accepted"] != len(findings):
        raise ValueError("diagnostic and persisted finding count mismatch")
    return {
        "schema": "review_eval_run/v1", "engine": "review_global_v1",
        "experiment_id": str(experiment_id), "ordinal": ordinal,
        "document_id": str(run["document_id"]), "revision_id": str(run["document_revision_id"]),
        "project_id": str(run["project_id"]), "run_id": str(run["run_id"]),
        "profile": snapshot["profile"],
        "complete": bool(snapshot["complete"] and run["status"] == "COMPLETE" and not open_reservations),
        "settled_cost_usd": str(spent_usd), "latency_ms": snapshot["latency_ms"],
        "input_tokens": snapshot["input_tokens"], "output_tokens": snapshot["output_tokens"],
        "open_reservations": open_reservations,
        "diagnostics": snapshot["diagnostics"], "findings": findings,
    }


async def load_export(
    session: AsyncSession, *, tenant_id: UUID, project_id: UUID,
    document_id: UUID, revision_id: UUID, experiment_id: UUID, ordinal: int,
) -> dict[str, Any]:
    params = {"tenant": str(tenant_id), "project": str(project_id),
              "document": str(document_id), "revision": str(revision_id)}
    artifacts = (await session.execute(text("""
        SELECT r.run_id, r.document_id, r.document_revision_id, r.project_id,
               r.source_sha256, r.status, a.payload -> 'n4_review_diagnostics' AS snapshot
          FROM public.document_artifacts a
          JOIN public.n4_extraction_runs r
            ON r.tenant_id = a.tenant_id AND r.project_id = a.project_id
           AND r.document_id = a.document_id AND r.document_revision_id = a.document_revision_id
           AND r.run_id::text = a.payload -> 'n4_review_diagnostics' ->> 'run_id'
         WHERE a.tenant_id = CAST(:tenant AS uuid) AND a.project_id = CAST(:project AS uuid)
           AND a.document_id = CAST(:document AS uuid)
           AND a.document_revision_id = CAST(:revision AS uuid)
           AND a.payload ? 'n4_review_diagnostics'
    """), params)).mappings().all()
    if not artifacts:
        raise ValueError("no persisted WP3b result for this document/revision")
    run = artifacts[0]
    snapshot = run["snapshot"]
    if any(row["run_id"] != run["run_id"] or row["snapshot"] != snapshot for row in artifacts):
        raise ValueError("ambiguous persisted result for this document/revision")
    params["run"] = str(run["run_id"])
    findings = (await session.execute(text("""
        SELECT finding_id, claim FROM public.n4_candidate_findings
         WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
         ORDER BY finding_key
    """), params)).mappings().all()
    usage = (await session.execute(text("""
        SELECT COALESCE(sum(spent_usd), 0) AS spent,
               count(*) FILTER (WHERE status IN ('RESERVED','UNKNOWN')) AS open
          FROM public.n4_usage_reservations
         WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
    """), params)).mappings().one()
    return export_payload(snapshot=snapshot, run=run, rows=findings,
                          spent_usd=Decimal(usage["spent"]), open_reservations=int(usage["open"]),
                          experiment_id=experiment_id, ordinal=ordinal)


def write_private(root: Path, payload: Mapping[str, Any]) -> Path:
    path = root / f"{UUID(payload['run_id'])}.json"
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


async def run_export(args: argparse.Namespace) -> None:
    from src.config import settings

    root = private_root(args.private_root)
    targets = read_manifest(args.manifest, root)
    engine = create_async_engine(settings.database_url_async, echo=False,
                                 isolation_level="REPEATABLE READ", hide_parameters=True)
    try:
        payloads = []
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SET TRANSACTION READ ONLY"))
            await session.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                                  {"tenant": str(args.tenant_id)})
            for target in targets:
                payloads.append(await load_export(
                    session, tenant_id=args.tenant_id, project_id=target.project_id,
                    document_id=target.document_id, revision_id=target.revision_id,
                    experiment_id=args.experiment_id, ordinal=target.ordinal,
                ))
        if len({p["run_id"] for p in payloads}) != len(payloads):
            raise ValueError("manifest resolves to duplicate runs")
        if any((root / f"{UUID(p['run_id'])}.json").exists() for p in payloads):
            raise ValueError("private output already exists")
        for payload in payloads:
            write_private(root, payload)
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--private-root", required=True, type=Path)
    for name in ("tenant-id", "experiment-id"):
        parser.add_argument(f"--{name}", required=True, type=UUID)
    try:
        asyncio.run(run_export(parser.parse_args()))
    except Exception as exc:
        # Never print a DB exception, raw rows, a path or document text.
        print(f"review_eval_run failed: {type(exc).__name__}")
        return 1
    print("review_eval_run: private export completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
