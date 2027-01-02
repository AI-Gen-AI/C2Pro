"""One-shot robustness ingestion runner. Default is strictly offline."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import mimetypes
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import yaml

ROOT = Path(__file__).resolve().parent
PROJECTS = "/api/v1/projects"
SUCCESS = {"analyzed", "review_required"}
FAILED = {"error", "failed_retryable", "needs_changes"}
ACTIVE = {"uploaded", "processing", "analysis_pending", "parsed"}
REJECT_CODES = {400, 415, 422}
REJECT_OUTCOMES = {"reject_explicitly", "extract_or_explicit_unsupported"}
FIELDS = (
    "case_id",
    "file",
    "kind",
    "expected_outcome",
    "project_id",
    "document_id",
    "upload_http",
    "poll_http",
    "poll_count",
    "final_status",
    "elapsed_seconds",
    "status_check",
    "detail",
    "started_utc",
    "finished_utc",
)


class StopRun(RuntimeError):
    """Stop without issuing another upload when authority or state is uncertain."""


def utc_now():
    return datetime.now(UTC)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases(root):
    path = root / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = manifest["cases"]
    if manifest.get("synthetic") is not True or len(cases) != 22:
        raise ValueError("Expected exactly 22 synthetic cases")
    if [c["id"] for c in cases] != [f"ROB-{i:02}" for i in range(1, 23)]:
        raise ValueError("Unexpected case IDs")
    for case in cases:
        source = root / case["file"]
        if (
            source.resolve().parent != root.resolve()
            or digest(source) != case["sha256"]
        ):
            raise ValueError(f"Fixture integrity failure: {case['id']}")
    return cases, digest(path)


def approved_origin(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("G2 must provide an HTTPS API origin")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Use an API origin, not a path or query")
    return value.rstrip("/")


def read_approval(path, cases, manifest_hash):
    approval = json.loads(path.read_text(encoding="utf-8"))
    if (
        approval.get("approved_by") != "G2"
        or approval.get("environment") != "integrated-uat"
    ):
        raise ValueError("Explicit G2 pilot approval required")
    if approval.get("manifest_sha256") != manifest_hash:
        raise ValueError("Approval does not bind this manifest")
    if not approval.get("approval_ref", "").strip():
        raise ValueError("G2 approval reference required")
    if datetime.fromisoformat(approval["expires_utc"]) <= utc_now():
        raise ValueError("G2 approval expired")
    approval["base_url"] = approved_origin(approval["base_url"])
    approval["tenant_id"] = str(UUID(approval["tenant_id"]))
    projects = approval["project_ids"]
    if set(projects) != {c["id"] for c in cases}:
        raise ValueError("G2 must approve all 22 project IDs")
    projects = {key: str(UUID(value)) for key, value in projects.items()}
    if len(set(projects.values())) != 22:
        raise ValueError("Use 22 distinct empty pilot projects")
    approval["project_ids"] = projects
    return approval


def document_type(case):
    return case["kind"].split("_", 1)[0]


def project_path(project_id):
    return f"{PROJECTS}/{project_id}/documents"


def list_docs(client, project_id, row=None):
    response = client.get(project_path(project_id), params={"skip": 0, "limit": 100})
    if row is not None:
        row["poll_http"] = response.status_code
        row["poll_count"] += 1
    if response.status_code != 200:
        raise StopRun(f"list_http_{response.status_code}")
    return response.json()


def check_empty_projects(client, approval):
    for project_id in approval["project_ids"].values():
        response = client.get(f"{PROJECTS}/{project_id}")
        if response.status_code != 200:
            raise StopRun(f"project_http_{response.status_code}")
        data = response.json()
        if (data.get("id"), data.get("tenant_id")) != (
            project_id,
            approval["tenant_id"],
        ):
            raise StopRun("project_identity_mismatch")
        result = list_docs(client, project_id)
        if result.get("total_count") != 0 or result.get("items") != []:
            raise StopRun("nonempty_or_unverified_project")


def initial_row(case, project_id):
    return {
        "case_id": case["id"],
        "file": case["file"],
        "kind": case["kind"],
        "expected_outcome": case["expected"]["outcome"],
        "project_id": project_id,
        "document_id": "",
        "upload_http": "",
        "poll_http": "",
        "poll_count": 0,
        "final_status": "not_run",
        "elapsed_seconds": "",
        "status_check": "NOT_RUN",
        "detail": "",
        "started_utc": "",
        "finished_utc": "",
    }


def upload(client, case, row, approval, root):
    source = root / case["file"]
    media = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    with source.open("rb") as stream:
        response = client.post(
            project_path(row["project_id"]),
            files={"file": (source.name, stream, media)},
            data={"document_type": document_type(case)},
        )
    row["upload_http"] = response.status_code
    if response.status_code in REJECT_CODES:
        row["final_status"] = "rejected_http"
        row["detail"] = "rejection_reason_not_verified"
        row["status_check"] = (
            "EXPECTED_STATUS"
            if row["expected_outcome"] in REJECT_OUTCOMES
            else "UNEXPECTED_STATUS"
        )
        return False
    if response.status_code != 202:
        raise StopRun(f"upload_http_{response.status_code}")
    data = response.json()
    row["document_id"] = str(UUID(data["id"]))
    expected = (
        row["project_id"],
        approval["tenant_id"],
        document_type(case),
        source.name,
    )
    observed = (
        data.get("project_id"),
        data.get("tenant_id"),
        data.get("document_type"),
        data.get("filename"),
    )
    if expected != observed:
        raise StopRun("upload_identity_mismatch")
    return True


def find_document(result, row):
    items = result["items"]
    if len(items) != 1 or result["total_count"] != 1:
        raise StopRun("unexpected_project_document_count")
    item = items[0]
    if (item.get("id"), item.get("filename"), item.get("document_type")) != (
        row["document_id"],
        row["file"],
        row["kind"].split("_", 1)[0],
    ):
        raise StopRun("poll_identity_mismatch")
    return item


def evaluate_terminal(row, state):
    row["final_status"] = state
    reject = row["expected_outcome"] == "reject_explicitly"
    if state in SUCCESS:
        row["status_check"] = "UNEXPECTED_STATUS" if reject else "EXPECTED_STATUS"
    elif state == "error" and reject:
        row["status_check"] = "EXPECTED_STATUS"
        row["detail"] = "error_reason_not_verified"
    else:
        row["status_check"] = "UNEXPECTED_STATUS"


def wait_terminal(client, row, timeout, interval, approval):
    deadline = time.monotonic() + timeout
    expiry = datetime.fromisoformat(approval["expires_utc"])
    while time.monotonic() < deadline and utc_now() < expiry:
        item = find_document(list_docs(client, row["project_id"], row), row)
        state = item.get("lifecycle_status")
        row["final_status"] = (
            state if state in SUCCESS | FAILED | ACTIVE else "unknown_state"
        )
        if state in SUCCESS | FAILED:
            evaluate_terminal(row, state)
            return
        if state not in ACTIVE:
            raise StopRun("unrecognized_lifecycle")
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
    raise StopRun("timeout_or_approval_expired")


def run_case(client, case, row, approval, root, timeout, interval):
    start = time.monotonic()
    row["started_utc"] = utc_now().isoformat()
    try:
        if utc_now() >= datetime.fromisoformat(approval["expires_utc"]):
            raise StopRun("approval_expired")
        if upload(client, case, row, approval, root):
            wait_terminal(client, row, timeout, interval, approval)
        return row["final_status"] != "failed_retryable"
    except (StopRun, httpx.HTTPError, ValueError, KeyError, TypeError, OSError) as exc:
        # Never log response content, headers, credentials, or exception URLs.
        row["detail"] = str(exc) if isinstance(exc, StopRun) else type(exc).__name__
        row["status_check"] = "UNCONFIRMED"
        return False
    finally:
        row["finished_utc"] = utc_now().isoformat()
        row["elapsed_seconds"] = round(time.monotonic() - start, 3)


def private_report_path(output, base=None):
    """Resolve the report path inside the operator's directory, refusing links and escapes.

    The report is created with O_EXCL in mode 0600, so the only thing this adds is the
    guarantee that a supplied path cannot leave the directory the operator declared,
    cannot traverse a symbolic link and cannot overwrite an existing file.
    """
    base_dir = Path(base if base is not None else Path.cwd())
    if not base_dir.is_dir() or base_dir.is_symlink():
        raise ValueError("report_base_not_a_directory")
    base_resolved = base_dir.resolve(strict=True)
    candidate = Path(output)
    if candidate.is_symlink():
        raise ValueError("report_path_is_link")
    parent = candidate.parent.resolve(strict=True)
    if parent != base_resolved and base_resolved not in parent.parents:
        raise ValueError("report_path_outside_base")
    target = parent / candidate.name
    if not target.name or target.name in {".", ".."}:
        raise ValueError("report_path_invalid_name")
    if target.exists() or target.is_symlink():
        raise ValueError("report_path_exists")
    return target


def run_batch(client, cases, approval, root, output, timeout, interval, base=None):
    # Exclusive, private report; do not overwrite or reopen a previous batch.
    target = private_report_path(output, base)
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        stream.flush()
        try:
            check_empty_projects(client, approval)
            halted = False
            preflight_detail = ""
        except (StopRun, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            halted = True
            preflight_detail = (
                str(exc) if isinstance(exc, StopRun) else type(exc).__name__
            )
        all_expected = not halted
        for case in cases:
            row = initial_row(case, approval["project_ids"][case["id"]])
            if halted:
                row["detail"] = preflight_detail or "batch_halted_before_upload"
            else:
                halted = not run_case(
                    client, case, row, approval, root, timeout, interval
                )
            all_expected = all_expected and row["status_check"] == "EXPECTED_STATUS"
            writer.writerow(row)
            stream.flush()
            os.fsync(stream.fileno())
    return 0 if all_expected else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Enable pilot calls only with G2 approval",
    )
    parser.add_argument("--approval", type=Path, help="Local G2 authorization JSON")
    parser.add_argument(
        "--output", type=Path, help="New CSV path inside --output-dir; existing files are never overwritten"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("."),
        help="Directory the report must stay inside; symbolic links are refused",
    )
    parser.add_argument(
        "--timeout", type=int, default=3600, help="Maximum wait per case, seconds"
    )
    parser.add_argument(
        "--interval", type=int, default=10, help="Read-only poll interval, seconds"
    )
    args = parser.parse_args()
    cases, manifest_hash = load_cases(ROOT)
    if not args.execute:
        print(
            f"OFFLINE: {len(cases)} fixtures verified; manifest SHA-256 {manifest_hash}"
        )
        return 0
    if (
        args.approval is None
        or args.output is None
        or args.timeout <= 0
        or args.interval < 1
    ):
        parser.error("--execute requires --approval, --output and positive time limits")
    try:
        approval = read_approval(args.approval, cases, manifest_hash)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"Approval rejected ({type(exc).__name__})")
    token = os.environ.get("C2PRO_PILOT_TOKEN")
    if not token:
        parser.error("C2PRO_PILOT_TOKEN must be supplied by the approved operator")
    # Explicitly disable transport retries, redirects, and ambient proxies.
    with httpx.Client(
        base_url=approval["base_url"],
        headers={"Authorization": f"Bearer {token}"},
        transport=httpx.HTTPTransport(retries=0, trust_env=False),
        follow_redirects=False,
        trust_env=False,
        timeout=30,
    ) as client:
        return run_batch(
            client,
            cases,
            approval,
            ROOT,
            args.output,
            args.timeout,
            args.interval,
            base=args.output_dir,
        )


if __name__ == "__main__":
    raise SystemExit(main())
