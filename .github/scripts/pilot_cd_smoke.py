#!/usr/bin/env python3
"""Pilot CD smoke test.

Runs after a pilot deployment and answers one question: can a real buyer
journey still happen on the pilot we just deployed?

  1. The API is alive, ready (PostgreSQL + Redis) and its workers consume the
     queues the app publishes to.
  2. The web app answers on the pilot URL and is served by Vercel (it sits
     behind Vercel Deployment Protection, so the project's automation bypass
     secret is sent when it is configured).
  3. Anonymous API reads are refused.
  4. A test user can sign in (Clerk) and the API accepts the session.
  5. That user can read a project's plan: the WBS tree and the procurement plan
     (packages). With PILOT_SMOKE_PROJECT_ID the project is one seeded for the
     smoke and both plans must carry data; without it the smoke creates (or
     reuses) its own project, so the read path is still exercised end to end and
     nothing depends on data loaded by another flow. That second form is a BASIC
     smoke: it checks that the endpoints answer with the right shape, it does not
     accredit reading a populated plan, and it says so in its output and in the
     job summary. Only the seeded form accredits the functional gate.

Standard library only: the runner has Python 3 and nothing else is installed.
Every ambiguity fails closed. The session JWT is held in memory and never
printed, logged or written to an artifact.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

CLERK_API = "https://api.clerk.com/v1"
TIMEOUT = 20
HEALTH_ATTEMPTS = 3
REQUIRED_QUEUE_PREFIXES = ("document_ingestion", "analysis", "maintenance")
# Project the smoke creates for itself when PILOT_SMOKE_PROJECT_ID is not set.
SMOKE_PROJECT_CODE = "PILOT-CD-SMOKE"
SMOKE_PROJECT_NAME = "Pilot CD smoke"


class SmokeError(RuntimeError):
    """A pilot check did not hold."""


def require_env(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise SmokeError(f"{name} is not set")
    return value


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    accept: tuple[int, ...] = (200,),
) -> tuple[int, Any, dict[str, str]]:
    """One HTTP call. Returns (status, decoded body or text, headers)."""
    data = json.dumps(body).encode() if body is not None else None
    all_headers = {"Accept": "application/json", "User-Agent": "c2pro-pilot-cd-smoke/1.0"}
    all_headers.update(headers or {})
    if data is not None:
        all_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=all_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            status = response.status
            raw = response.read(200_000)
            response_headers = {k.lower(): v for k, v in response.headers.items()}
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read(200_000)
        response_headers = {k.lower(): v for k, v in exc.headers.items()}
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SmokeError(f"{url} is unreachable: {exc}") from exc

    try:
        decoded: Any = json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        decoded = raw.decode("utf-8", "replace")

    if status not in accept:
        detail = decoded if isinstance(decoded, str) else json.dumps(decoded)[:400]
        raise SmokeError(f"{method} {url} returned HTTP {status}: {detail}")
    return status, decoded, response_headers


def api_base() -> str:
    base = require_env("PILOT_API_URL").rstrip("/")
    return base if base.endswith("/api/v1") else base + "/api/v1"


# ---------------------------------------------------------------------------
# 1. Health
# ---------------------------------------------------------------------------


def check_health(base: str) -> None:
    _, body, _ = request_with_retries(base + "/health/live")
    if not isinstance(body, dict) or body.get("status") != "ok":
        raise SmokeError(f"/health/live did not report status ok: {body}")
    print("PASS /health/live status=ok")

    _, body, _ = request_with_retries(base + "/health/ready")
    if not isinstance(body, dict):
        raise SmokeError(f"/health/ready returned no object: {body}")
    if body.get("status") != "healthy" or body.get("database") != "up":
        raise SmokeError(f"/health/ready is not healthy: {body}")
    if body.get("redis") not in ("up", "in_memory_fallback", "not_configured"):
        raise SmokeError(f"/health/ready reports redis {body.get('redis')!r}")
    print(f"PASS /health/ready status=healthy database=up redis={body.get('redis')}")

    _, body, _ = request_with_retries(base + "/health/worker")
    if not isinstance(body, dict) or body.get("status") != "healthy":
        raise SmokeError(f"/health/worker is not healthy: {body}")
    consumers = body.get("workers_consuming_queue") or []
    if not consumers:
        raise SmokeError(f"/health/worker reports no worker consuming the queues: {body}")
    print(f"PASS /health/worker status=healthy workers={len(consumers)}")


def request_with_retries(url: str) -> tuple[int, Any, dict[str, str]]:
    last: SmokeError | None = None
    for attempt in range(1, HEALTH_ATTEMPTS + 1):
        try:
            return request(url)
        except SmokeError as exc:
            last = exc
            if attempt < HEALTH_ATTEMPTS:
                time.sleep(5)
    raise last or SmokeError(f"{url} failed")


# ---------------------------------------------------------------------------
# 2. Web
# ---------------------------------------------------------------------------


def check_web() -> None:
    url = require_env("PILOT_WEB_URL")
    # The pilot web sits behind Vercel Deployment Protection (SSO). The project's
    # Protection Bypass for Automation secret is what lets this probe through;
    # without it Vercel answers 401 and no page is served.
    bypass = (os.getenv("PILOT_VERCEL_BYPASS_SECRET") or "").strip()
    headers = {"x-vercel-protection-bypass": bypass} if bypass else {}
    try:
        status, body, response_headers = request(url, headers=headers, accept=(200,))
    except SmokeError as exc:
        if "HTTP 401" in str(exc) or "HTTP 403" in str(exc):
            raise SmokeError(
                f"{url} answered with Deployment Protection (401/403). Set the repository secret "
                "PILOT_VERCEL_BYPASS_SECRET to the pilot project's Protection Bypass for Automation "
                "secret, or exempt the pilot domain from Vercel Authentication."
            ) from exc
        raise
    text = body if isinstance(body, str) else json.dumps(body)
    if len(text) < 200:
        raise SmokeError(f"{url} answered HTTP {status} with {len(text)} bytes; that is not a page")
    served_by = response_headers.get("x-vercel-id", "")
    if not served_by:
        raise SmokeError(f"{url} did not answer with a Vercel header; it may not be the pilot web app")
    print(
        f"PASS web {url} HTTP {status} bytes={len(text)} vercel={served_by.split('-')[0]}"
        f" bypass={'yes' if bypass else 'no'}"
    )


# ---------------------------------------------------------------------------
# 3-5. Sign-in and plan read
# ---------------------------------------------------------------------------


def clerk_headers(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}", "Accept": "application/json"}


def clerk_user_id(secret: str, email: str) -> str:
    query = urllib.parse.urlencode({"email_address": email, "limit": 10})
    _, body, _ = request(f"{CLERK_API}/users?{query}", headers=clerk_headers(secret))
    users = body.get("data") if isinstance(body, dict) else body
    if not isinstance(users, list) or len(users) != 1:
        raise SmokeError(
            f"PILOT_CLERK_TEST_EMAIL matches {len(users) if isinstance(users, list) else 'no'} Clerk user(s); "
            "exactly one is required"
        )
    user_id = str(users[0].get("id") or "")
    if not user_id:
        raise SmokeError("the Clerk test user has no id")
    return user_id


def clerk_organization_id(secret: str, user_id: str) -> str:
    configured = (os.getenv("PILOT_CLERK_TEST_ORG_ID") or "").strip()
    if configured:
        return configured
    _, body, _ = request(
        f"{CLERK_API}/users/{user_id}/organization_memberships?limit=10",
        headers=clerk_headers(secret),
    )
    memberships = body.get("data") if isinstance(body, dict) else body
    if not isinstance(memberships, list) or len(memberships) != 1:
        raise SmokeError(
            f"the Clerk test user has {len(memberships) if isinstance(memberships, list) else 'no'} "
            "organization membership(s); set PILOT_CLERK_TEST_ORG_ID to the pilot tenant's organization"
        )
    organization = memberships[0].get("organization") or {}
    organization_id = str(organization.get("id") or "")
    if not organization_id:
        raise SmokeError("the Clerk test user's organization has no id")
    return organization_id


def sign_in(secret: str, email: str) -> str:
    if not secret.startswith(("sk_test_", "test_")):
        # Creating a session from the Backend API is a development-instance
        # operation. Against a live instance the right move is to stop, not to
        # find another way in.
        raise SmokeError(
            "PILOT_CLERK_SECRET_KEY is not a development instance key (sk_test_...); "
            "the smoke test does not mint sessions against a live instance"
        )
    user_id = clerk_user_id(secret, email)
    organization_id = clerk_organization_id(secret, user_id)
    _, session, _ = request(
        f"{CLERK_API}/sessions",
        method="POST",
        headers=clerk_headers(secret),
        body={"user_id": user_id, "active_organization_id": organization_id},
    )
    session_id = str(session.get("id") or "") if isinstance(session, dict) else ""
    if not session_id:
        raise SmokeError("Clerk did not return a session id")
    _, token, _ = request(
        f"{CLERK_API}/sessions/{session_id}/tokens",
        method="POST",
        headers=clerk_headers(secret),
        body={"expires_in_seconds": 300},
    )
    jwt = str(token.get("jwt") or "") if isinstance(token, dict) else ""
    if len(jwt) < 50:
        raise SmokeError("Clerk did not return a session token")
    print(f"PASS sign-in test user={email.split('@')[0][:2]}*** organization={organization_id}")
    return jwt


def project_list(base: str, bearer: dict[str, str]) -> list[dict[str, Any]]:
    _, body, _ = request(base + "/projects", headers=bearer)
    projects = body.get("items") if isinstance(body, dict) else body
    if not isinstance(projects, list):
        raise SmokeError(f"/projects returned no list: {str(body)[:300]}")
    return [item for item in projects if isinstance(item, dict)]


def smoke_project(base: str, bearer: dict[str, str], projects: list[dict[str, Any]]) -> tuple[str, bool]:
    """The project the plan read is checked against, and whether it is a seeded one."""
    configured = (os.getenv("PILOT_SMOKE_PROJECT_ID") or "").strip()
    if configured:
        return configured, True
    for item in projects:
        if item.get("code") == SMOKE_PROJECT_CODE:
            return str(item.get("id")), False
    status, body, _ = request(
        base + "/projects",
        method="POST",
        headers=bearer,
        body={"name": SMOKE_PROJECT_NAME, "code": SMOKE_PROJECT_CODE},
        accept=(200, 201),
    )
    created = body if isinstance(body, dict) else {}
    project_id = str(created.get("id") or created.get("project_id") or "")
    if not project_id:
        raise SmokeError(f"POST /projects created no project: HTTP {status} {str(body)[:300]}")
    print(f"created the smoke project {project_id} (code {SMOKE_PROJECT_CODE})")
    return project_id, False


def check_api_plan(base: str, jwt: str) -> tuple[bool, int, int]:
    """Check the plan read path. Returns (accredited, wbs_items, packages)."""
    bearer = {"Authorization": f"Bearer {jwt}"}

    try:
        request(base + "/projects", accept=(200,))
    except SmokeError as exc:
        if "HTTP 401" not in str(exc):
            raise
        print("PASS anonymous /projects refused (401)")
    else:
        raise SmokeError("anonymous /projects was accepted; the pilot API is not enforcing auth")

    projects = project_list(base, bearer)
    project_id, seeded = smoke_project(base, bearer, projects)
    if project_id not in {str(item.get("id")) for item in projects}:
        # A project created a moment ago may not be in the first page.
        projects = project_list(base, bearer)
        if project_id not in {str(item.get("id")) for item in projects}:
            raise SmokeError(
                f"the signed-in user cannot see the smoke project {project_id} "
                f"({len(projects)} project(s) visible)"
            )
    print(f"PASS /projects authenticated, {len(projects)} project(s), smoke project visible")

    _, plan, _ = request(base + f"/projects/{project_id}/wbs", headers=bearer)
    if not isinstance(plan, dict):
        raise SmokeError(f"/projects/{project_id}/wbs returned no object")
    if str(plan.get("project_id")) != project_id:
        raise SmokeError(f"the plan belongs to project {plan.get('project_id')}, not {project_id}")
    items = plan.get("total_items")
    if not isinstance(items, int):
        raise SmokeError(f"/projects/{project_id}/wbs returned no total_items: {str(plan)[:300]}")
    if not isinstance(plan.get("items"), list):
        raise SmokeError(f"/projects/{project_id}/wbs returned no items list")
    if seeded and items <= 0:
        raise SmokeError(f"the seeded project's WBS plan has no items: total_items={items}")
    if seeded and not plan.get("items"):
        raise SmokeError(
            f"the seeded project's WBS plan reports total_items={items} but returned no items"
        )
    print(
        f"PASS WBS plan /projects/{project_id}/wbs items={items}"
        + ("" if seeded else " (basic: shape only, not accredited)")
    )

    _, procurement, _ = request(base + f"/projects/{project_id}/procurement-plan", headers=bearer)
    if not isinstance(procurement, dict):
        raise SmokeError(f"/projects/{project_id}/procurement-plan returned no object")
    if str(procurement.get("project_id")) != project_id:
        raise SmokeError(
            f"the procurement plan belongs to project {procurement.get('project_id')}, not {project_id}"
        )
    packages = procurement.get("packages")
    if not isinstance(packages, list):
        raise SmokeError(f"/projects/{project_id}/procurement-plan returned no packages list")
    if seeded and not packages:
        raise SmokeError("the seeded project's procurement plan has no packages")
    print(
        f"PASS procurement plan /projects/{project_id}/procurement-plan packages={len(packages)}"
        + ("" if seeded else " (basic: shape only, not accredited)")
    )
    return seeded, items, len(packages)


def write_step_summary(title: str, detail: str, sha: str) -> None:
    """Best effort: the run's accreditation state is stated, never inferred."""
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [f"### {title}", "", f"- commit: `{sha or '(unknown)'}`", f"- {detail}", ""]
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
    except OSError:
        pass


def main() -> int:
    sha = (os.getenv("PILOT_CD_SHA") or "").strip()
    print(f"Pilot smoke for commit {sha or '(unknown)'}")
    try:
        base = api_base()
        check_health(base)
        check_web()
        secret = require_env("PILOT_CLERK_SECRET_KEY")
        jwt = sign_in(secret, require_env("PILOT_CLERK_TEST_EMAIL"))
        accredited, wbs_items, packages = check_api_plan(base, jwt)
    except SmokeError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        print(f"::error::Pilot smoke failed: {exc}", file=sys.stderr)
        return 1
    if accredited:
        detail = f"seeded fixture: WBS items={wbs_items}, procurement packages={packages}"
        print(f"Pilot smoke PASS (accredited). {detail}")
        write_step_summary("Pilot smoke: PASS (accredited)", detail, sha)
        return 0
    detail = (
        "no seeded fixture (PILOT_SMOKE_PROJECT_ID is not set): the WBS and procurement "
        "plans may be empty"
    )
    print(f"Pilot smoke BASIC PASS (not functionally accredited). {detail}", file=sys.stderr)
    print(
        "::warning::Pilot smoke is BASIC, not accredited: it checked that the plan endpoints "
        "answer with the right shape, not that a populated plan can be read. Set "
        "PILOT_SMOKE_PROJECT_ID to a seeded project to accredit the functional gate.",
        file=sys.stderr,
    )
    write_step_summary("Pilot smoke: BASIC pass (not accredited)", detail, sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
