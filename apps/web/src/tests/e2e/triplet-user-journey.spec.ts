/**
 * TS-E2E-TRIPLET-001 — one user, one project, four document families, one decision trail.
 *
 *   create project → upload contract (.docx) → processing → HITL approval → upload budget,
 *   schedule and technical specification → evaluate Coherence → Alerts / Health / Evidence →
 *   persistence
 *
 * WHAT IS REAL: the browser, the Next.js app, the FastAPI backend, PostgreSQL, the Celery
 * worker, the real .docx/.xlsx fixture files (test-data/triplet) and every request between
 * them. Nothing is route-mocked. The contract and the specification are .docx files, uploaded through
 * the same dialog a user sees (PQ-HITL-09 S2 accepts .pdf/.docx for those families and refuses .docx
 * for the structured budget and schedule).
 *
 * WHAT IS NOT: the AI. This suite runs with C2PRO_AI_MOCK=1 / C2PRO_EMBEDDINGS_MOCK=1, so the
 * contract analysis returns "not assessed" and the human approval is REQUIRED, never skipped.
 * The journey records which mode it ran in and fails if the HITL gate was bypassed.
 *
 * WHAT IT DOES NOT PROVE: it is not PQ-HITL-09 S1–S8. The specification is accepted and stored but
 * yields no coherence evidence today (no clauses), there is no revision B / What Changed, no Clerk
 * relogin (persistence is checked from a fresh browser context restored from the saved session) and no
 * cross-tenant denial here. Every step is reported as PARTIAL / NOT_EXERCISED, never as UAT PASS.
 */
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { openProjects, requireExpectedOrganization, signInWithClerk } from "./support/p0b-auth";
import { readProjectTabs } from "./support/pj01/health";
import { Pj01RunRecorder } from "./support/pj01/run-recorder";
import { uploadDocumentThroughUi } from "./support/pj01/upload";

const FIXTURE_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "triplet");
const manifest = JSON.parse(readFileSync(path.join(FIXTURE_DIR, "triplet.manifest.json"), "utf8")) as {
  expected_rules: string[];
  expected_provisional: string[];
  contract: { completion_deadline: string };
  sha256: Record<string, string>;
  specification: { document_type: "technical_spec" };
};
const fixture = (name: string): string => path.join(FIXTURE_DIR, name);

// The authentic PQ-HITL-09 / ACC-01 (#1049) matrix: step ids and titles come from it, never from this
// test. Every step stays NOT_VERIFIED for UAT; this journey only reports how much of each step it
// actually exercised.
const MATRIX_PATH = path.resolve(
  process.cwd(),
  "..",
  "api",
  "tests",
  "fixtures",
  "pq_hitl_09_multidoc_journey_matrix_v1.json",
);
const matrixSteps = (
  JSON.parse(readFileSync(MATRIX_PATH, "utf8")) as { scenarios: { step_id: string; title: string }[] }
).scenarios;
type StepCoverage = { state: "PARTIAL" | "NOT_EXERCISED"; note: string };
const coverage: Record<string, StepCoverage> = Object.fromEntries(
  matrixSteps.map((step) => [step.step_id, { state: "NOT_EXERCISED", note: "not part of this journey" } as StepCoverage]),
);
const markStep = (stepId: string, state: StepCoverage["state"], note: string): void => {
  coverage[stepId] = { state, note };
};

const AI_IS_MOCKED = process.env.C2PRO_AI_MOCK === "1";
// S3 acceptance is explicit opt-in: normal S2/S8 runs stay unchanged.
const S3_REQUIRE_TECHNICAL_APPROVAL = process.env.S3_REQUIRE_TECHNICAL_APPROVAL === "1";
const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = `Triplet Journey ${runTag}`;
const projectCode = `TJ${runTag}`;

const DOCUMENT_BUDGET_MS = 240_000;

/** Click the project tab whose link points at `/projects/{id}/<segment>` (tabs are links). */
async function openProjectTab(page: Page, projectId: string, segment: string): Promise<void> {
  const tabs = await readProjectTabs(page);
  const tab = tabs.find((candidate) => new RegExp(`/projects/${projectId}/${segment}(?:[/?#]|$)`).test(candidate.href));
  expect(tab, `a visible "${segment}" project tab (tabs: ${tabs.map((t) => t.name).join(", ")})`).toBeTruthy();
  await page.locator(`nav[aria-label="Pestañas del proyecto"] a[href="${tab?.href}"]`).first().click();
  await page.waitForURL(new RegExp(`/projects/${projectId}/${segment}`), { timeout: 30_000 });
}

function documentRow(page: Page, filename: string) {
  return page
    .getByTestId(/^document-row-/)
    .filter({ has: page.getByTestId("document-name").filter({ hasText: filename }) });
}

async function expectDocumentState(page: Page, filename: string, state: RegExp): Promise<void> {
  await expect(
    documentRow(page, filename).getByTestId("document-status-badge"),
    `${filename} must reach ${state} without a manual reload`,
  ).toHaveText(state, { timeout: DOCUMENT_BUDGET_MS });
}

type PolledDocument = {
  id?: string;
  filename?: string;
  status?: string | null;
  lifecycle_status?: string | null;
  status_detail?: string | null;
  document_type?: string | null;
};

type S2UploadedSource = {
  filename: string;
  documentType: string;
  documentId: string;
  taskId: string | null;
};

/** User-facing acceptance probe: API read-back of the exact uploaded bytes, not a mock. */
async function verifyS2FourSourceLedger(
  page: Page,
  projectId: string,
  sources: S2UploadedSource[],
): Promise<void> {
  expect(sources, "S2 must upload exactly four source families").toHaveLength(4);
  expect(new Set(sources.map((s) => s.documentId)).size, "distinct persisted document IDs").toBe(4);
  for (const source of sources) {
    expect(source.taskId, `${source.filename}: the worker must have been enqueued`).toBeTruthy();
    const expectedHash = manifest.sha256[source.filename];
    expect(expectedHash, `${source.filename}: pinned fixture hash must exist`).toMatch(/^[a-f0-9]{64}$/);
    expect(
      createHash("sha256").update(readFileSync(fixture(source.filename))).digest("hex"),
      `${source.filename}: original fixture bytes changed without updating the manifest`,
    ).toBe(expectedHash);
  }

  const result = await page.evaluate(async ({ projectId: id, sources: requested }) => {
    const token = await window.Clerk?.session?.getToken();
    if (!token) throw new Error("S2_AUTH_CONTEXT_MISSING");
    const headers = { Authorization: `Bearer ${token}` };
    const listing = await fetch(`/api/v1/projects/${id}/documents?limit=100`, { headers });
    const list = listing.ok
      ? (await listing.json()) as { items?: { id: string; filename: string; document_type: string }[] }
      : null;
    const reads = await Promise.all(requested.map(async (source) => {
      const revisions = await fetch(`/api/v1/documents/${source.documentId}/revisions`, { headers });
      const revisionRows = revisions.ok
        ? (await revisions.json()) as { revision_id: string; rev_no?: number }[]
        : [];
      const revisionId = revisionRows[0]?.revision_id;
      const download = revisionId
        ? await fetch(`/api/v1/documents/${source.documentId}/download?revision_id=${encodeURIComponent(revisionId)}`, { headers })
        : null;
      const bytes = download?.ok ? Array.from(new Uint8Array(await download.arrayBuffer())) : [];
      return {
        id: source.documentId,
        revisionHttp: revisions.status,
        revisions: revisionRows,
        downloadHttp: download?.status ?? 0,
        bytes,
      };
    }));
    return { listHttp: listing.status, rows: list?.items ?? [], reads };
  }, { projectId, sources });

  expect(result.listHttp, "the authenticated project documents API must respond").toBe(200);
  for (const source of sources) {
    const matches = result.rows.filter((row) => row.id === source.documentId && row.filename === source.filename);
    expect(matches, `${source.filename}: exact identity must be listed once`).toHaveLength(1);
    expect(matches[0]?.document_type, `${source.filename}: canonical persisted document type`).toBe(source.documentType);
    const read = result.reads.find((item) => item.id === source.documentId);
    expect(read?.revisionHttp, `${source.filename}: revision lineage read-back`).toBe(200);
    expect(read?.revisions, `${source.filename}: exactly one immutable genesis revision`).toHaveLength(1);
    expect(read?.revisions[0]?.rev_no, `${source.filename}: genesis version`).toBe(1);
    expect(read?.revisions[0]?.revision_id, `${source.filename}: durable revision identity`).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    );
    expect(read?.downloadHttp, `${source.filename}: authenticated original-byte read-back`).toBe(200);
    expect(
      createHash("sha256").update(Buffer.from(read?.bytes ?? [])).digest("hex"),
      `${source.filename}: exact bytes persisted and readable through the API`,
    ).toBe(manifest.sha256[source.filename]);
  }
  test.info().annotations.push({
    type: "s2-source-ledger",
    description: JSON.stringify({
      projectId,
      sources: sources.map((s) => ({
        filename: s.filename, type: s.documentType, documentId: s.documentId,
        revisionId: result.reads.find((r) => r.id === s.documentId)?.revisions[0]?.revision_id,
        sha256: manifest.sha256[s.filename],
      })),
    }),
  });
}


/** Reject malformed families at the same authenticated API and prove zero durable rows. */
async function verifyS2RejectedUploads(page: Page, projectId: string): Promise<void> {
  const observed = await page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    if (!token) throw new Error("S2_AUTH_CONTEXT_MISSING");
    const headers = { Authorization: `Bearer ${token}` };
    const list = async (): Promise<string[]> => {
      const response = await fetch(`/api/v1/projects/${id}/documents?limit=100`, { headers });
      if (!response.ok) throw new Error(`S2_LIST_FAILED: ${response.status}`);
      const json = (await response.json()) as { items: { id: string }[] };
      return json.items.map((item) => item.id).sort();
    };
    const before = await list();
    const cases = [
      { filename: "invalid-budget.docx", type: "budget", status: 400 },
      { filename: "invalid-schedule.docx", type: "schedule", status: 400 },
      { filename: "unsupported-technical.bin", type: "technical_spec", status: 415 },
    ];
    const results = [];
    for (const negative of cases) {
      const form = new FormData();
      form.append("document_type", negative.type);
      form.append("file", new File(["invalid-fixture"], negative.filename, { type: "application/octet-stream" }));
      const response = await fetch(`/api/v1/projects/${id}/documents`, {
        method: "POST", headers, body: form,
      });
      results.push({ filename: negative.filename, expected: negative.status, actual: response.status });
    }
    return { before, after: await list(), results };
  }, projectId);

  for (const result of observed.results) {
    expect(result.actual, `${result.filename}: exact backend refusal code`).toBe(result.expected);
  }
  expect(observed.before, "four accepted documents before invalid uploads").toHaveLength(4);
  expect(observed.after, "invalid uploads must add no documents to the project").toEqual(observed.before);
  test.info().annotations.push({
    type: "s2-negative-uploads",
    description: JSON.stringify({ projectId, results: observed.results, unchangedDocuments: observed.after.length }),
  });
}

/** Remember the latest documents-list answer the APP itself received (no extra requests). */
function trackDocumentsList(page: Page, projectId: string): () => PolledDocument[] {
  let latest: PolledDocument[] = [];
  const listPath = new RegExp(`/projects/${projectId}/documents/?$`);
  page.on("response", async (response) => {
    if (response.request().method() !== "GET" || !response.ok()) return;
    if (!listPath.test(new URL(response.url()).pathname)) return;
    try {
      const body = (await response.json()) as { items?: PolledDocument[] } | PolledDocument[];
      latest = Array.isArray(body) ? body : (body.items ?? []);
    } catch {
      // not a JSON list: leave the previous answer
    }
  });
  return () => latest;
}

/**
 * The contract's state AFTER the human approval. Distinguishes two different defects:
 * - it becomes "Analyzed" only after a manual reload  → the page does not self-update (UX finding);
 * - it never becomes "Analyzed", even after reloads    → the approval did not settle (hard failure,
 *   reported with the backend's own answer).
 */
async function expectApprovedDocumentSettled(
  page: Page,
  filename: string,
  latestList: () => PolledDocument[],
): Promise<void> {
  const badge = () => documentRow(page, filename).getByTestId("document-status-badge");
  const analysed = /analy[sz]ed/i;
  try {
    await expect(badge()).toHaveText(analysed, { timeout: 120_000 });
    return;
  } catch {
    test.info().annotations.push({
      type: "finding",
      description: `DOCUMENT_STATE_STALE_WITHOUT_RELOAD: ${filename} still read "${await badge()
        .innerText()
        .catch(() => "?")}" 120 s after the approval`,
    });
  }
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    await page.reload();
    await page.getByTestId("documents-page").waitFor({ state: "visible", timeout: 30_000 });
    const text = await badge().innerText({ timeout: 10_000 }).catch(() => "");
    if (analysed.test(text)) {
      test.info().annotations.push({
        type: "finding",
        description: `DOCUMENT_NEEDS_RELOAD: ${filename} is Analyzed on the server but the page did not show it without a reload`,
      });
      return;
    }
    await page.waitForTimeout(8_000);
  }
  const mine = latestList().find((item) => item.filename === filename);
  throw new Error(
    `TRIPLET_APPROVAL_NOT_SETTLED: ${filename} never became Analyzed after the approval. ` +
      `Backend list answer: ${JSON.stringify(mine ?? latestList().map((i) => i.filename))}`,
  );
}

async function createProjectThroughWizard(page: Page): Promise<string> {
  await openProjects(page);
  await page.goto("/projects/new");
  await expect(page).toHaveURL(/\/projects\?create=1/, { timeout: 30_000 });
  const wizard = page.getByRole("dialog", { name: "Create project" });
  await expect(wizard).toBeVisible();
  await wizard.getByTestId("project-name-input").fill(projectName);
  await wizard.getByTestId("project-code-input").fill(projectCode);
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Next step" }).click();
  await wizard.getByTestId("client-name-input").fill("Triplet Journey Client");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Review project" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(projectName);
  await wizard.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 60_000 });
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})\//)?.[1];
  if (!projectId) throw new Error("TRIPLET_PROJECT_ID_UNRESOLVED");
  return projectId;
}

type EvaluatedAlert = { rule_id?: string; severity?: string; message?: string };

/** Another tenant's project, seeded for the isolation step (tests/e2e_seed/seed_wedge.py). */
const FOREIGN_PROJECT_ID = "00000000-0000-0000-0000-00000000c3f1";
const FOREIGN_PROJECT_NAME = "Foreign Tenant Confidential Project";

/** Sign out the way a user does: the header's user menu. */
async function signOutThroughUi(page: Page): Promise<void> {
  const userButton = page.getByRole("button", { name: /user menu/i });
  await expect(userButton).toBeVisible({ timeout: 30_000 });
  await userButton.click();
  const signOut = page.getByRole("menuitem", { name: /sign out/i });
  await expect(signOut).toBeVisible({ timeout: 15_000 });
  await signOut.click();
  await page.waitForURL(/\/sign-in/, { timeout: 30_000 });
}

test.describe("TS-E2E-TRIPLET-001: contract → HITL → budget + schedule → coherence → persistence", () => {
  test(`AI ${AI_IS_MOCKED ? "MOCKED" : "NOT mocked"}: the triplet raises budget and schedule alerts`, async ({
    browser,
    baseURL,
  }) => {
    test.setTimeout(900_000);
    test.info().annotations.push({
      type: "ai",
      description: AI_IS_MOCKED
        ? "MOCKED: C2PRO_AI_MOCK=1, C2PRO_EMBEDDINGS_MOCK=1 — no Claude call is exercised"
        : "NOT mocked: a real model is in the loop",
    });
    const recorder = Pj01RunRecorder.fromEnv();
    recorder.record("aiMocked", AI_IS_MOCKED);

    // S1: a brand-new browser context with NO restored session. The user signs in live through Clerk
    // (the documented @clerk/testing flow: a sign-in ticket minted by the Clerk backend API for the
    // configured E2E identity, consumed by the real Clerk client) and the Organization/tenant is
    // proven before anything else happens. It is not the hosted sign-in form.
    // `browser.newContext()` inherits the project's `use.storageState` (the restored session), so the
    // empty state is explicit: Clerk refuses a sign-in over an existing session ("already signed in").
    const context = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await test.step("S1: sign in live with Clerk (no restored session)", async () => {
      await signInWithClerk(page);
      await requireExpectedOrganization(page);
      await openProjects(page);
      const userId = await page.evaluate(() => window.Clerk?.user?.id ?? null);
      expect(userId, "a live Clerk session must exist").toBeTruthy();
      recorder.record("clerkUserId", userId);
    });

    // 1 ── a user creates a project
    const projectId = await test.step("create the project through the wizard", () =>
      createProjectThroughWizard(page));

    markStep(
      "S1",
      "PARTIAL",
      "live Clerk session (sign-in ticket for the E2E identity, Organization/tenant proven) and project created through the UI; not the hosted sign-in form",
    );

    const latestDocuments = trackDocumentsList(page, projectId);

    await test.step("S2: an unsupported file type is refused by the upload dialog and nothing is sent", async () => {
      const uploadPosts: string[] = [];
      const onRequest = (request: { method(): string; url(): string }): void => {
        if (
          request.method() === "POST" &&
          new RegExp(`/projects/${projectId}/documents/?$`).test(new URL(request.url()).pathname)
        ) {
          uploadPosts.push(request.url());
        }
      };
      page.on("request", onRequest);
      await page.getByRole("button", { name: /subir documento/i }).click();
      const surface = page.getByTestId("document-upload-surface");
      await expect(surface).toBeVisible({ timeout: 15_000 });
      await page.setInputFiles('input[type="file"]', {
        name: "payload.bin",
        mimeType: "application/octet-stream",
        buffer: Buffer.from("not a project document"),
      });
      await expect(surface.getByText(/unsupported file type: \.bin/i)).toBeVisible({ timeout: 15_000 });
      page.off("request", onRequest);
      expect(uploadPosts, "a refused file must never reach the backend").toEqual([]);
      await page.keyboard.press("Escape");
      await expect(surface).toBeHidden({ timeout: 15_000 });
      test.info().annotations.push({
        type: "s2-scope",
        description: "UI gate only: the backend 415 for unsupported extensions is not exercised by this journey",
      });
    });

    // 2 ── uploads the contract and waits for it, without reloading
    const contract = await test.step("upload the contract", () =>
      uploadDocumentThroughUi(page, recorder, {
        projectId,
        filePath: fixture("triplet-contract.docx"),
        documentType: "contract",
      }));

    // 3 ── the contract needs a human decision (the HITL gate must not be bypassed)
    await test.step("the contract waits for human review", async () => {
      await expectDocumentState(page, "triplet-contract.docx", /review required|analy[sz]ed/i);
      const badge = await documentRow(page, "triplet-contract.docx")
        .getByTestId("document-status-badge")
        .innerText();
      if (AI_IS_MOCKED) {
        expect(badge, "with the AI mocked the analysis is 'not assessed': approval is required").toMatch(
          /review required/i,
        );
      }
      recorder.record("contractStateBeforeApproval", badge);
    });

    await test.step("approve the contract in the review queue (HITL)", async () => {
      const cta = documentRow(page, "triplet-contract.docx").getByTestId("document-review-cta");
      if ((await cta.count()) === 0) {
        // Real AI may analyse without a review; with the mock this branch is a failure above.
        return;
      }
      await cta.first().click();
      await expect(page.getByTestId("review-page")).toBeVisible({ timeout: 30_000 });
      const approve = page.locator('[data-testid^="approve-"]').first();
      await expect(approve, "a review item with an approve action").toBeVisible({ timeout: 60_000 });
      await expect(approve).toBeEnabled({ timeout: 120_000 });
      const approved = page.waitForResponse(
        (response) =>
          response.request().method() === "POST" && /\/hitl\/queue\/[^/]+\/approve/.test(response.url()),
        { timeout: 120_000 },
      );
      await approve.click();
      await expect(page.getByRole("dialog", { name: /aprobar elemento de revisión/i })).toBeVisible();
      await page.getByRole("button", { name: /confirmar aprobación/i }).click();
      const response = await approved;
      const approvalBody = (await response.text().catch(() => "")).slice(0, 400);
      test.info().annotations.push({
        type: "hitl-approval",
        description: `HTTP ${response.status()} ${approvalBody}`,
      });
      expect(response.status(), `the approval must be accepted: ${approvalBody}`).toBeLessThan(300);
      recorder.record("hitlApprovalStatus", response.status());
    });

    await test.step("the approved contract finishes analysis and persists", async () => {
      await openProjectTab(page, projectId, "documents");
      await expectApprovedDocumentSettled(page, "triplet-contract.docx", latestDocuments);
      markStep(
        "S5",
        "PARTIAL",
        "one review item approved by a human through the UI; ledger immutability and the optimistic-concurrency fence are not asserted here",
      );
    });

    // 4 ── four upload receipts must bind one project, four distinct IDs and exact source types.
    const budget = await test.step("upload the budget", () =>
      uploadDocumentThroughUi(page, recorder, {
        projectId,
        filePath: fixture("triplet-budget.xlsx"),
        documentType: "budget",
      }));
    const schedule = await test.step("upload the schedule", () =>
      uploadDocumentThroughUi(page, recorder, {
        projectId,
        filePath: fixture("triplet-schedule.xlsx"),
        documentType: "schedule",
      }));
    const technical = await test.step("upload the technical specification (fourth family)", () =>
      uploadDocumentThroughUi(page, recorder, {
        projectId,
        filePath: fixture("triplet-specification.docx"),
        documentType: manifest.specification.document_type,
      }));
    await test.step("S2: API read-back of original bytes, canonical types and revision IDs", () =>
      verifyS2FourSourceLedger(page, projectId, [
        { filename: "triplet-contract.docx", documentType: "contract", ...contract },
        { filename: "triplet-budget.xlsx", documentType: "budget", ...budget },
        { filename: "triplet-schedule.xlsx", documentType: "schedule", ...schedule },
        { filename: "triplet-specification.docx", documentType: "technical_spec", ...technical },
      ]));
    await test.step("S2: invalid types rejected by backend without persistent side effects", () =>
      verifyS2RejectedUploads(page, projectId));
    await test.step("budget and schedule finish processing", async () => {
      await expectDocumentState(page, "triplet-budget.xlsx", /analy[sz]ed|parsed/i);
      await expectDocumentState(page, "triplet-schedule.xlsx", /analy[sz]ed|parsed/i);
      await expectDocumentState(page, "triplet-specification.docx", /parsed|analy[sz]ed|review required/i);
      recorder.record(
        "specificationState",
        await documentRow(page, "triplet-specification.docx").getByTestId("document-status-badge").innerText(),
      );
      markStep(
        "S2",
        "PARTIAL",
        "four canonical types + original SHA256 bytes, genesis revision IDs and worker task receipts verified by authenticated API; AI mocked and no independent PostgreSQL UAT, so PARTIAL",
      );
    });

    // The S3-specific lane requires an actual source approval for the technical
    // specification. An ingestion-status badge or an LLM response by itself is
    // never trusted technical evidence, much less assessed compliance.
    if (S3_REQUIRE_TECHNICAL_APPROVAL) {
      await test.step("S3: approve technical source explicitly through Clerk HITL", async () => {
        await openProjectTab(page, projectId, "documents");
        const row = documentRow(page, "triplet-specification.docx");
        const action = row.getByTestId("document-review-cta");
        await expect.poll(
          () => action.count(),
          {
            message: "S3_TECHNICAL_REVIEW_UNAVAILABLE: parsed technical source has no human approval action; inspect RAG/graph/checkpoint and do not trust it implicitly",
            timeout: DOCUMENT_BUDGET_MS,
          },
        ).toBeGreaterThan(0);
        await action.first().click();
        await expect(page.getByTestId("review-page")).toBeVisible({ timeout: 30_000 });
        const approve = page.locator('[data-testid^="approve-"]').first();
        await expect(approve, "technical-source review item must be available").toBeEnabled({ timeout: 120_000 });
        const approved = page.waitForResponse(
          (response) => response.request().method() === "POST"
            && new RegExp("/hitl/queue/[^/]+/approve").test(response.url()),
          { timeout: 120_000 },
        );
        await approve.click();
        await expect(page.getByRole("dialog", { name: /aprobar elemento de revisión/i })).toBeVisible();
        await page.getByRole("button", { name: /confirmar aprobación/i }).click();
        const response = await approved;
        expect(response.status(), "technical-source approval must succeed").toBeLessThan(300);
        test.info().annotations.push({
          type: "s3-technical-source-approval",
          description: JSON.stringify({
            projectId, documentId: technical.documentId,
            status: response.status(), sourceOnly: true,
          }),
        });
        await openProjectTab(page, projectId, "documents");
        await expectApprovedDocumentSettled(page, "triplet-specification.docx", latestDocuments);
      });
    }

    // 5 ── evaluates Coherence
    const evaluated = await test.step("evaluate coherence", async () => {
      await openProjectTab(page, projectId, "coherence");
      const evaluateButton = page.getByRole("button", { name: /^evaluar coherencia$/i });
      await expect(evaluateButton, "the triplet is complete: evaluation is available").toBeEnabled({
        timeout: 60_000,
      });
      const answered = page.waitForResponse(
        (response) =>
          response.request().method() === "POST" && /\/coherence\/evaluate/.test(response.url()),
        { timeout: 180_000 },
      );
      await evaluateButton.click();
      const response = await answered;
      expect(response.status(), "coherence evaluation must succeed").toBeLessThan(300);
      return (await response.json()) as {
        alerts?: EvaluatedAlert[];
        overall_score?: number | null;
        score_missing_dimensions?: string[];
        category_breakdown?: { category: string; state?: string; score?: number | null }[];
      };
    });

    await test.step("the evaluation names every expected discrepancy", () => {
      const rules = new Set((evaluated.alerts ?? []).map((alert) => alert.rule_id));
      for (const rule of manifest.expected_rules) {
        expect(rules, `${rule} must be raised by the triplet`).toContain(rule);
      }
      // A schedule date read from a submitted file is an observation, not an approved baseline: it
      // is shown as a PROVISIONAL advisory and must never appear as a confirmed breach.
      for (const rule of manifest.expected_provisional) {
        expect(rules, `${rule} must be shown as a provisional risk`).toContain(rule);
      }
      expect(rules, "a submitted schedule never confirms a breach").not.toContain("DET-CRS-SCHDEAD");
      // A source-approved technical specification now contributes cited
      // requirements, not proof of compliance. Health must explicitly keep its
      // technical dimension unassessed even if the text looks perfectly compliant.
      if (S3_REQUIRE_TECHNICAL_APPROVAL) {
        expect(evaluated.overall_score, "S3 must not fabricate a numeric headline").toBeNull();
        expect(evaluated.score_missing_dimensions ?? [], "TECHNICAL not assessed").toContain("TECHNICAL");
        const technicalDimension = (evaluated.category_breakdown ?? []).find(
          (entry) => entry.category.toUpperCase() === "TECHNICAL",
        );
        expect(technicalDimension, "six-dimension Health must include TECHNICAL").toBeDefined();
        expect(technicalDimension?.state, "source approval is not technical compliance").toBe("unassessed");
        expect(technicalDimension?.score, "unverified TECHNICAL remains NULL").toBeNull();
        test.info().annotations.push({
          type: "s3-technical-health",
          description: JSON.stringify({
            projectId, documentId: technical.documentId,
            technicalState: technicalDimension?.state, technicalScore: technicalDimension?.score,
            overallScore: evaluated.overall_score,
            missingDimensions: evaluated.score_missing_dimensions,
          }),
        });
      }
      // A withheld score must say why (AUDIT_INCOMPLETE); a null score without a reason would be a
      // hidden failure.
      if (evaluated.overall_score === null || evaluated.overall_score === undefined) {
        expect(rules, "a withheld score must be explained by AUDIT_INCOMPLETE").toContain("AUDIT_INCOMPLETE");
        test.info().annotations.push({
          type: "finding",
          description: "SCORE_WITHHELD_AUDIT_INCOMPLETE: no coherence score for contract + budget + schedule + specification",
        });
      }
      recorder.record("evaluatedRules", [...rules]);
      markStep(
        "S3",
        "PARTIAL",
        `evaluation ran on four families (the specification adds no evidence yet); score ${evaluated.overall_score ?? "withheld (AUDIT_INCOMPLETE)"}; the six-dimension Health vector is not asserted dimension by dimension`,
      );
    });

    // 6 ── sees Alerts, Health and Evidence
    await test.step("Alerts lists the discrepancies", async () => {
      await openProjectTab(page, projectId, "alerts");
      // The score is withheld, yet the evidence-backed discrepancies must be durable (#1110): the
      // Alerts table lists them. A hard assertion: this was the journey's known red.
      await expect
        .poll(async () => page.locator("table tbody tr").count(), {
          message:
            "ALERTS_NOT_PERSISTED: the evaluation raised the discrepancies but the Alerts table does not list them",
          timeout: 30_000,
        })
        .toBeGreaterThanOrEqual(manifest.expected_rules.length + manifest.expected_provisional.length);

      // S4: an alert must lead to its source. Only the clause link exists today (the XLSX row is named in
      // the evidence text, not linked), so this checks the clause -> evidence navigation.
      const evidenceLink = page.getByRole("link", { name: /^ver la evidencia de /i }).first();
      await expect(evidenceLink, "a persisted alert must link to its contract clause").toBeVisible({
        timeout: 30_000,
      });
      await evidenceLink.click();
      await page.waitForURL(new RegExp(`/projects/${projectId}/evidence\\?documentId=`), { timeout: 30_000 });
      await expect(page.getByText(/could not load|failed to load/i)).toHaveCount(0);
      markStep(
        "S4",
        "PARTIAL",
        "alert -> contract clause evidence page; the schedule row is not a first-class link and no WBS linkage is asserted",
      );
    });

    await test.step("Health is reachable and honest (no error state)", async () => {
      await openProjectTab(page, projectId, "(?:health|analysis)");
      await expect(page.getByRole("region", { name: "Salud del documento" })).toBeVisible({ timeout: 60_000 });
      for (const state of ["health-error", "health-unavailable", "health-not-found"]) {
        await expect(page.getByTestId(state)).toHaveCount(0);
      }
    });

    await test.step("Evidence opens the contract the completion date came from", async () => {
      await openProjectTab(page, projectId, "documents");
      await documentRow(page, "triplet-contract.docx").getByRole("link").first().click();
      await page.waitForURL(new RegExp(`/projects/${projectId}/evidence\\?documentId=${contract.documentId}`), {
        timeout: 30_000,
      });
      await expect(page.getByText(/could not load|failed to load/i)).toHaveCount(0);
    });

    // 7 ── a human decision on a persisted alert, then S8: sign out, denial, sign in again, isolation
    const decided = await test.step("a person approves one persisted alert", async () => {
      await openProjectTab(page, projectId, "alerts");
      const firstRow = page.locator("table tbody tr").first();
      await expect(firstRow).toBeVisible({ timeout: 30_000 });
      const title = (await firstRow.locator("td").first().innerText()).trim();
      await firstRow.getByRole("button", { name: /^aprobar:/i }).click();
      const dialog = page.getByRole("dialog", { name: /aprobar alerta/i });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("checkbox").check();
      const answered = page.waitForResponse(
        (response) => response.request().method() !== "GET" && /alerts/.test(new URL(response.url()).pathname),
        { timeout: 60_000 },
      );
      await dialog.getByRole("button", { name: /confirmar aprobación/i }).click();
      expect((await answered).status(), "the alert decision must be accepted").toBeLessThan(300);
      await expect(
        page.locator("table tbody tr").filter({ hasText: title }).first().locator("td").nth(2),
      ).toHaveText(/aprobada/i, { timeout: 30_000 });
      return title;
    });

    await test.step("S8: signed out, the project is denied and shows no data", async () => {
      await signOutThroughUi(page);
      await page.goto(`/projects/${projectId}/documents`);
      await expect(page).toHaveURL(/sign-in/, { timeout: 30_000 });
      await expect(page.getByText("triplet-contract.docx")).toHaveCount(0);
    });

    await test.step("S8: signing in again restores the same project, documents, alerts and decision", async () => {
      await signInWithClerk(page);
      await requireExpectedOrganization(page);
      await page.goto(`/projects/${projectId}/documents`);
      await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 30_000 });
      for (const name of ["triplet-contract.docx", "triplet-budget.xlsx", "triplet-schedule.xlsx", "triplet-specification.docx"]) {
        await expect(
          documentRow(page, name),
          `${name} must be listed once after signing in again (documents page rendered, row missing)`,
        ).toHaveCount(1, { timeout: 30_000 });
      }
      await page.goto(`/projects/${projectId}/alerts`);
      await expect
        .poll(async () => page.locator("table tbody tr").count(), { timeout: 30_000 })
        .toBeGreaterThanOrEqual(manifest.expected_rules.length + manifest.expected_provisional.length);
      await expect(
        page.locator("table tbody tr").filter({ hasText: decided }).first().locator("td").nth(2),
        "the human decision must survive logout and login",
      ).toHaveText("Aprobada", { timeout: 30_000 });
    });

    await test.step("Report: downloads the authenticated Journey Excel workbook", async () => {
      await page.goto(`/projects/${projectId}/report`);
      const download = page.waitForEvent("download");
      await page.getByRole("button", { name: "Descargar Excel" }).click();
      const workbook = await download;
      expect(workbook.suggestedFilename()).toBe(`journey-${projectId}.xlsx`);
      const workbookPath = await workbook.path();
      expect(workbookPath, "the browser must receive a binary workbook").toBeTruthy();
      const bytes = readFileSync(workbookPath!);
      expect(bytes.length, "the workbook must not be empty").toBeGreaterThan(4);
      expect(bytes.subarray(0, 2).toString("ascii"), "an XLSX is a ZIP container").toBe("PK");
    });

    // CORE proof is opt-in ONLY for the owner-authorized CI run; a successfully
    // uploaded triplet with no current decisions is NOT a complete CORE.
    if (process.env.C2PRO_REQUIRE_CORE_PILOT === "1") {
      await test.step("CORE Pilot: N11 decision visible through the real Current State backend and UI", async () => {
        const inspection = await page.evaluate(async (projectId) => {
          const token = await window.Clerk?.session?.getToken();
          const response = await fetch(`/api/v1/projects/${projectId}/reports/current-state`, {
            headers: token ? { Authorization: `Bearer ${token}` } : {},
          });
          const data = response.ok ? await response.json() as {
            sections?: { decision_proposals?: {
              status?: string;
              status_reason?: string | null;
              data?: { items?: Array<{
                source_document_id: string; source_revision_id: string;
                proposed_action: string; status: string;
              }> };
            } };
          } : null;
          return {
            status: response.status,
            section: data?.sections?.decision_proposals?.status ?? "MISSING",
            statusReason: data?.sections?.decision_proposals?.status_reason ?? null,
            items: data?.sections?.decision_proposals?.data?.items ?? [],
          };
        }, projectId);
        expect(inspection.status, "Current State must respond after logout and relogin").toBe(200);
        test.info().annotations.push({
          type: "core-n11-read-result",
          description: JSON.stringify({ status: inspection.section, reason: inspection.statusReason }),
        });
        expect(
          inspection.section,
          `N11 current revision reader must be available; backend reason: ${inspection.statusReason ?? "none"}`,
        ).toBe("available");
        expect(inspection.items.length, "N11 should offer at least one concrete EPC action").toBeGreaterThan(0);
        const sourceIds = new Set([
          contract.documentId, budget.documentId, schedule.documentId, technical.documentId,
        ]);
        for (const item of inspection.items) {
          expect(item.status, "the model cannot approve its own recommendations")
            .toBe("PROPOSED_REQUIRES_HUMAN_REVIEW");
          expect(sourceIds.has(item.source_document_id), "the action must cite one of the four originals")
            .toBe(true);
          expect(item.source_revision_id, "the action must identify the actual immutable revision")
            .toMatch(/^[0-9a-f-]{36}$/);
          expect(item.proposed_action.trim().length, "action must contain usable content").toBeGreaterThan(15);
        }
        await page.goto(`/projects/${projectId}/report`);
        await expect(page.getByTestId("current-state-decision-proposals"))
          .toBeVisible({ timeout: 60_000 });
        const sourceLink = page.getByRole("link", { name: /inspect source document revision/i }).first();
        await expect(sourceLink, "N16/report must render a revision-bound evidence link").toBeVisible();
        const href = await sourceLink.getAttribute("href");
        expect(href).toContain(`/projects/${projectId}/evidence?documentId=`);
        expect(href).toContain("revisionId=");
        test.info().annotations.push({
          type: "core-pilot",
          description: JSON.stringify({
            projectId, decisionCount: inspection.items.length,
            linkedDocumentCount: new Set(inspection.items.map((x) => x.source_document_id)).size,
            sourceNavigation: "revision_bound",
            status: "PENDING_PROJECT_GRAPH_SQL_GATE",
          }),
        });
      });
    }

    await test.step("S8: another tenant's project is denied, with no data and no 2xx", async () => {
      const statuses: { url: string; status: number }[] = [];
      page.on("response", (response) => {
        const url = new URL(response.url());
        if (url.pathname.includes(FOREIGN_PROJECT_ID)) statuses.push({ url: url.pathname, status: response.status() });
      });
      await page.goto(`/projects/${FOREIGN_PROJECT_ID}/documents`);
      await expect(page.getByTestId("documents-page").or(page.getByText(/not found|no access|unavailable/i)).first())
        .toBeVisible({ timeout: 30_000 })
        .catch(() => undefined);
      await page.waitForTimeout(3_000); // let the page's own requests settle before reading them
      await expect(page.getByText(FOREIGN_PROJECT_NAME)).toHaveCount(0);
      // Every API request the page made for the foreign project must be a denial, never a 2xx.
      const apiCalls = statuses.filter((entry) => entry.url.startsWith("/api/"));
      expect(apiCalls.length, "the page must have asked the API about the foreign project").toBeGreaterThan(0);
      expect(
        apiCalls.filter((entry) => ![401, 403, 404].includes(entry.status)),
        `the API must deny every request for another tenant's project: ${JSON.stringify(apiCalls)}`,
      ).toEqual([]);
      recorder.record("foreignProjectRequests", statuses);
      markStep(
        "S8",
        "PARTIAL",
        "UI sign-out, denial while signed out, live Clerk sign-in again, same project/documents/alerts and the human decision persisted, another tenant's project denied (one direction: the E2E user cannot see it; no second Clerk identity); no runtime SHA check",
      );
    });

    await context.close();

    // The authentic matrix steps and how much of each this journey exercised. Nothing here is a UAT
    // result: every step stays NOT_VERIFIED until a real, non-mocked run is reviewed.
    await test.step("report PQ-HITL-09 step coverage (not a UAT result)", () => {
      markStep("S6", "NOT_EXERCISED", "no revision B, no What Changed / Current State comparison");
      markStep(
        "S7",
        "NOT_EXERCISED",
        "cross-document rules run, but there is no approved canonical WBS in this journey",
      );
      for (const step of matrixSteps) {
        const entry = coverage[step.step_id];
        test.info().annotations.push({
          type: `pq-hitl-09:${step.step_id}`,
          description: `${entry.state} — ${step.title} — ${entry.note}`,
        });
      }
      recorder.record("pqHitl09Coverage", coverage);
    });
  });
});
