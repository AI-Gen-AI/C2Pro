"""WP14 B2: explicit, one-time pilot backfill of verified project creators.

Never discovers or guesses historical creators. A private operator manifest
must enumerate the exact approved tenant/project/creator triples and cite
the actual G2 approval in issue #1342 plus a creator-evidence reference.
Dry-run is the default and does not connect to any database. Apply requires
an explicitly designated pilot DSN and a second acknowledgement; the operator
must verify the external approval and the target before using it. The SQL
function is owner/operator-only, transactional and never revives a grant.
No production run is authorized by the presence of this script.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

APPROVAL = re.compile(r"https://github\.com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-[0-9]+")
REPO = Path(__file__).resolve().parents[3]
FIELDS = {"tenant_id", "project_id", "creator_user_id", "approval_reference", "evidence_reference"}


class BackfillRefused(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    tenant_id: UUID
    project_id: UUID
    creator_user_id: UUID
    approval_reference: str
    evidence_reference: str


def load_manifest(path: Path) -> list[Entry]:
    # Never commit real project IDs or creator evidence to the public checkout.
    resolved = path.resolve(strict=True)
    metadata = resolved.stat()
    if (
        path.is_symlink() or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077
        or resolved.is_relative_to(REPO) or metadata.st_size > 64 * 1024
    ):
        raise BackfillRefused("PRIVATE_MANIFEST_REQUIRED")
    raw = json.loads(resolved.read_text())
    if not isinstance(raw, dict) or set(raw) != {"environment", "entries"} or raw["environment"] != "pilot":
        raise BackfillRefused("PILOT_MANIFEST_REQUIRED")
    rows = raw["entries"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise BackfillRefused("EXPLICIT_PROJECT_LIST_REQUIRED")
    result: list[Entry] = []
    seen: set[tuple[UUID, UUID]] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise BackfillRefused("INVALID_MANIFEST_ENTRY")
        approval, evidence = row["approval_reference"], row["evidence_reference"]
        if not isinstance(approval, str) or not APPROVAL.fullmatch(approval):
            raise BackfillRefused("EXACT_1342_APPROVAL_REFERENCE_REQUIRED")
        if not isinstance(evidence, str) or not 1 <= len(evidence.strip()) <= 512:
            raise BackfillRefused("CREATOR_EVIDENCE_REFERENCE_REQUIRED")
        entry = Entry(UUID(row["tenant_id"]), UUID(row["project_id"]), UUID(row["creator_user_id"]), approval, evidence.strip())
        pair = (entry.tenant_id, entry.project_id)
        if pair in seen:
            raise BackfillRefused("DUPLICATE_PROJECT_PAIR")
        seen.add(pair)
        result.append(entry)
    return result


async def apply(entries: list[Entry], database_url: str) -> int:
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if not database_url.startswith("postgresql+asyncpg://"):
        raise BackfillRefused("EXPLICIT_PILOT_POSTGRES_DSN_REQUIRED")
    engine = create_async_engine(database_url, echo=False, hide_parameters=True)
    try:
        # All manifest entries succeed or none do. No global user/tenant scan.
        async with engine.begin() as conn:
            created = 0
            for entry in entries:
                await conn.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                   {"t": str(entry.tenant_id)})
                result = await conn.execute(
                    text("SELECT public.project_review_creator_backfill(:t, :p, :u, :a, :e)"),
                    {"t": entry.tenant_id, "p": entry.project_id, "u": entry.creator_user_id,
                     "a": entry.approval_reference, "e": entry.evidence_reference},
                )
                created += int(result.scalar_one())
            return created
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Default; no database connection.")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-authorized-pilot", action="store_true")
    parser.add_argument("--approval-reference")
    args = parser.parse_args(argv)
    try:
        entries = load_manifest(args.manifest)
        if not args.apply:
            print(json.dumps({"mode": "dry-run", "project_pairs": len(entries),
                              "database_connected": False, "written": 0}))
            return 0
        database_url = os.environ.get("C2PRO_B2_PILOT_DATABASE_URL", "")
        if (
            not args.confirm_authorized_pilot
            or os.environ.get("C2PRO_B2_BACKFILL_TARGET") != "pilot"
            or not database_url
            or not args.approval_reference
            or any(entry.approval_reference != args.approval_reference for entry in entries)
        ):
            raise BackfillRefused("EXPLICIT_APPROVAL_AND_PILOT_TARGET_REQUIRED")
        created = asyncio.run(apply(entries, database_url))
        print(json.dumps({"mode": "apply", "project_pairs": len(entries), "grants_created": created}))
        return 0
    except Exception as exc:
        # Avoid exception texts/DSNs/private manifest contents in logs.
        print(json.dumps({"status": "REFUSED", "error_type": type(exc).__name__}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
