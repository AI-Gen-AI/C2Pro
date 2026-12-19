/**
 * Building blocks of the integral S1–S8 runner. Each one does what a signed-in person does (UI) or what the
 * application's own authenticated API answers; none writes to the database and none forges an event.
 */
import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, type Locator, type Page, type Response } from "@playwright/test";

import { clickProjectTab, readProjectTabs } from "../pj01/health";
import type { ChangeDetail, TimelineItem } from "../../../pj01/what-changed-evaluator";
import type { Pj01RunRecorder } from "../pj01/run-recorder";
import { callApi, itemsOf, str, strOrNull, waitFor, type Json } from "./api";

export const SETTLE_BUDGET_MS = 240_000;

/** Click the project tab whose link points at `/projects/{id}/<segment>` (tabs are links; no typed URL). */
export async function openProjectTab(page: Page, projectId: string, segment: string): Promise<void> {
  const tabs = await readProjectTabs(page);
  const tab = tabs.find((candidate) => new RegExp(`/projects/${projectId}/${segment}(?:[/?#]|$)`).test(candidate.href));
  expect(tab, `a visible "${segment}" project tab (tabs: ${tabs.map((t) => t.name).join(", ")})`).toBeTruthy();
  await page.locator(`nav[aria-label="Pestañas del proyecto"] a[href="${tab?.href}"]`).first().click();
  await page.waitForURL(new RegExp(`/projects/${projectId}/${segment}`), { timeout: 30_000 });
}
const FAILED_STATES = ["error", "failed_retryable", "needs_changes"];

// ── documents ──────────────────────────────────────────────────────────────────────────────────────────────
export async function listDocuments(page: Page, projectId: string): Promise<Json[]> {
  const answer = await callApi(page, `/api/v1/projects/${projectId}/documents?limit=100`);
  expect(answer.status, "documents readable").toBe(200);
  return itemsOf(answer.data);
}

/** Poll the application until the document reaches one of `accept`; any failure state is a hard error. */
export async function waitForDocument(
  page: Page,
  projectId: string,
  documentId: string,
  accept: string[],
  timeoutMs = SETTLE_BUDGET_MS,
): Promise<Json> {
  return waitFor(
    page,
    `document ${documentId} reaches ${accept.join("|")}`,
    async () => {
      const document = (await listDocuments(page, projectId)).find((item) => item.id === documentId);
      const state = str(document?.lifecycle_status);
      if (document && accept.includes(state)) return document;
      if (FAILED_STATES.includes(state) && !accept.includes(state)) {
        throw new Error(`INTEGRAL_DOCUMENT_FAILED: ${documentId} is ${state}`);
      }
      return null;
    },
    { timeoutMs },
  );
}

export interface RevisionRow {
  revNo: number | null;
  revisionId: string;
  blobHash: string;
  trustState: string | null;
  isCurrent: boolean;
  currentBasis: string | null;
}

export async function readRevisions(page: Page, documentId: string): Promise<RevisionRow[]> {
  const answer = await callApi(page, `/api/v1/documents/${documentId}/revisions`);
  expect(answer.status, `revisions of ${documentId} readable`).toBe(200);
  return itemsOf(answer.data)
    .map((row) => ({
      revNo: typeof row.rev_no === "number" ? row.rev_no : null,
      revisionId: str(row.revision_id),
      blobHash: str(row.blob_hash),
      trustState: strOrNull(row.trust_state),
      isCurrent: row.is_current === true,
      currentBasis: strOrNull(row.current_basis),
    }))
    .sort((a, b) => (a.revNo ?? 0) - (b.revNo ?? 0) || a.revisionId.localeCompare(b.revisionId));
}

// ── human decisions through the review queue ───────────────────────────────────────────────────────────────
export interface HumanDecision {
  itemId: string;
  rowId: string;
  status: string;
  decidedBy: string;
  decidedAt: string;
  generation: number | null;
}

/**
 * Open the document's review from its row (as a person does) and return the card of THAT document's item: the
 * queue may hold other documents' items, so the decision is always addressed to the card of this item.
 */
export async function openReviewCard(
  page: Page,
  recorder: Pj01RunRecorder,
  projectId: string,
  documentId: string,
): Promise<{ itemId: string; card: Locator }> {
  const document = (await listDocuments(page, projectId)).find((item) => item.id === documentId);
  const itemId = str(document?.review_item_id);
  if (!itemId) throw new Error(`INTEGRAL_NO_REVIEW_ITEM: ${documentId} offers no review item (state ${str(document?.lifecycle_status)})`);
  await clickProjectTab(page, recorder, projectId, "documents", "DOCUMENTS_TAB_NOT_NAVIGABLE");
  await page.waitForURL(new RegExp(`/projects/${projectId}/documents`), { timeout: 30_000 });
  const row = page.getByTestId(`document-row-${documentId}`);
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.getByTestId("document-review-cta").first().click();
  await expect(page.getByTestId("review-page")).toBeVisible({ timeout: 30_000 });
  const card = page.getByTestId(`review-item-${itemId}`);
  await expect(card, "the review card of this document's item").toBeVisible({ timeout: 60_000 });
  return { itemId, card };
}

const decisionFrom = async (response: Response): Promise<HumanDecision> => {
  expect(response.status(), await response.text().catch(() => "")).toBeLessThan(300);
  const body = (await response.json()) as Json & { item_data?: { thread_id?: string } };
  const generation = Number(str(body.item_data?.thread_id).match(/:g(\d+):/)?.[1] ?? NaN);
  return {
    itemId: str(body.item_id),
    rowId: str(body.row_id),
    status: str(body.current_status),
    decidedBy: str(body.approved_by),
    decidedAt: str(body.approved_at),
    generation: Number.isNaN(generation) ? null : generation,
  };
};

export interface FindingDecisionsOutcome {
  /** The review card offers the per-finding surface (it only does for a candidate-bound analysis review). */
  surfaced: boolean;
  findings: number;
  decided: Array<{ ordinal: number; action: string }>;
  scopeStatesProvisional: boolean;
  reviewStillPending: boolean;
  /** After a full page reload every decision is still shown (it came from the ledger, not from client state). */
  persistedAfterReload: boolean;
  /** The review row the panel is bound to (read from the panel itself) and the pins the server's read model reports. */
  reviewRowId: string;
  artifactHash: string;
  ledgerRevision: number | null;
  /** What the ledger actually holds per finding ordinal after the decisions (null = undecided), read back from the API. */
  persistedActions: Array<string | null>;
}

/** What a controlled candidate was seeded with: the panel must show exactly this, or the run fails with the cause. */
export interface ExpectedFindings {
  findings: number;
  reviewRowId: string;
  artifactHash: string;
}

/** The hard ceiling of every wait on the findings panel (an assertion timeout, never a fixed sleep). */
export const FINDINGS_PANEL_BUDGET_MS = 30_000;

export interface FindingsPanelReading {
  reviewRowId: string;
  findings: number;
}

/**
 * The panel can first paint from a cached read taken BEFORE the candidate was replaced (stale-while-revalidate) and
 * only then show the fresh one. A controlled candidate therefore must not be read at the first paint: wait -- with the
 * assertion's own retry, at most FINDINGS_PANEL_BUDGET_MS in total -- until the panel shows exactly the findings the
 * seed created, for the very review row the seed returned. Anything else is an explicit failure with its cause; a
 * run never "succeeds" with zero decisions when findings were expected.
 */
export async function awaitFindingsPanel(
  card: Locator,
  expected: Pick<ExpectedFindings, "findings" | "reviewRowId">,
  budgetMs: number = FINDINGS_PANEL_BUDGET_MS,
): Promise<FindingsPanelReading> {
  const deadline = Date.now() + Math.min(budgetMs, FINDINGS_PANEL_BUDGET_MS);
  const left = () => Math.max(1, deadline - Date.now());
  const region = card.getByRole("region", { name: "Hallazgos de este análisis" });
  try {
    await expect(region).toBeVisible({ timeout: left() });
  } catch (error) {
    throw new Error(`INTEGRAL_FINDINGS_PANEL_NOT_SURFACED: the card shows no findings panel within ${budgetMs} ms (the read failed or the review is not candidate-bound)`, { cause: error });
  }
  const reviewRowId = ((await region.getAttribute("data-testid")) ?? "").replace(/^review-findings-/, "");
  if (reviewRowId !== expected.reviewRowId) {
    throw new Error(`INTEGRAL_FINDINGS_PANEL_ROW_MISMATCH: the panel is bound to review row "${reviewRowId}" but the seed created the candidate on "${expected.reviewRowId}"`);
  }
  const items = region.locator("li[data-testid^='finding-']");
  try {
    await expect(items).toHaveCount(expected.findings, { timeout: left() });
  } catch (error) {
    const shown = await items.count().catch(() => -1);
    throw new Error(`INTEGRAL_FINDINGS_PANEL_COUNT_MISMATCH: the panel shows ${shown} finding(s) but the seed created ${expected.findings} on review row ${expected.reviewRowId} (waited ${budgetMs} ms for the fresh read)`, { cause: error });
  }
  return { reviewRowId, findings: expected.findings };
}

export interface FindingsReadback {
  artifactHash: string;
  ledgerRevision: number | null;
  actions: Array<string | null>;
}

/** The server's own read model of a review's findings: the pins and what the ledger holds per ordinal. */
export async function readFindingsBack(page: Page, reviewRowId: string): Promise<FindingsReadback> {
  const answer = await callApi(page, `/api/v1/hitl/reviews/${reviewRowId}/findings`);
  if (answer.status !== 200) throw new Error(`INTEGRAL_FINDINGS_READBACK_FAILED: HTTP ${answer.status} reading the findings of review row ${reviewRowId}`);
  const body = answer.data as Json;
  const findings = Array.isArray(body.findings) ? (body.findings as Json[]) : [];
  const revision = Number(body.ledger_revision);
  return {
    artifactHash: str(body.artifact_hash),
    ledgerRevision: Number.isNaN(revision) ? null : revision,
    actions: [...findings]
      .sort((a, b) => Number(a.ordinal) - Number(b.ordinal))
      .map((f) => strOrNull((f.current as Json | null)?.action)),
  };
}

export const FINDING_TEXTS = {
  dismissReason: "Superseded by change order 7: the price revision is capped there.",
  needsInfoReason: "Ask legal whether the warranty cap exists in the annex.",
  correctionReason: "The deemed-approval period is 14 days, not 30.",
  correctionText: "Silence for 14 days is deemed approval of the proposed subcontractor.",
} as const;

/**
 * Which provisional decisions a run takes on a review. `four-actions` is the NEGATIVE scenario (it leaves a finding
 * undecided on purpose, so the approval gate must refuse); `confirm` is the POSITIVE one (only CONFIRMED, only the listed ordinals).
 */
export type FindingPlan =
  | { kind: "four-actions" }
  | { kind: "confirm"; ordinals: number[] }
  // Real-AI vertical: ONE finding confirmed as it stands and ONE dismissed with a typed reason. Nothing else is decided
  // and the review itself is neither approved nor rejected.
  | { kind: "confirm-and-dismiss"; confirm: number; dismiss: number; dismissReason: string };

const SHOWN: Record<string, string> = {
  CONFIRMED: "Confirmed (provisional)",
  DISMISSED: "Dismissed (provisional)",
  NEEDS_INFO: "Needs more information (provisional)",
  CORRECTION_PROPOSED: "Correction proposed (provisional)",
};

/**
 * S5 (granular): on the pending card, take one provisional decision per finding through the UI -- Confirm (0),
 * Dismiss with a typed reason (1), Needs info with a typed reason (2), Propose correction with reason and text (3) --
 * WITHOUT touching Approve / Reject, then reload the page and check that every decision is still shown.
 * When the provider yields no findings the surface says so and nothing is decided: reported, never invented.
 */
export async function decideFindingsThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string; plan?: FindingPlan; expected?: ExpectedFindings },
): Promise<FindingDecisionsOutcome> {
  const plan: FindingPlan = options.plan ?? { kind: "four-actions" };
  const { expected } = options;
  const { itemId, card } = await openReviewCard(page, recorder, options.projectId, options.documentId);
  const regionOf = (scope: Locator) => scope.getByRole("region", { name: "Hallazgos de este análisis" });
  let region = regionOf(card);
  let reviewRowId = "";
  if (expected) {
    // A controlled candidate: the panel must show exactly what the seed created, for the seed's own review row.
    reviewRowId = (await awaitFindingsPanel(card, expected)).reviewRowId;
    const pins = await readFindingsBack(page, reviewRowId);
    if (pins.artifactHash !== expected.artifactHash) {
      throw new Error(`INTEGRAL_FINDINGS_ARTIFACT_MISMATCH: the read model pins artifact ${pins.artifactHash} but the seed created ${expected.artifactHash}`);
    }
  }
  const surfaced = await region.waitFor({ state: "visible", timeout: FINDINGS_PANEL_BUDGET_MS }).then(() => true).catch(() => false);
  if (!surfaced) {
    if (expected) throw new Error("INTEGRAL_FINDINGS_PANEL_NOT_SURFACED: the findings panel disappeared after it had shown the seeded findings");
    return { surfaced: false, findings: 0, decided: [], scopeStatesProvisional: false, reviewStillPending: true, persistedAfterReload: false, reviewRowId: "", artifactHash: "", ledgerRevision: null, persistedActions: [] };
  }
  const findings = await region.locator("li[data-testid^='finding-']").count();
  // Without a seed the panel itself says which review row it is bound to: read it so the persisted decisions can be read back.
  if (!reviewRowId) reviewRowId = ((await region.getAttribute("data-testid")) ?? "").replace(/^review-findings-/, "");
  const scope = ((await region.locator("[data-testid^='review-findings-scope-']").textContent()) ?? "").toLowerCase();
  const scopeStatesProvisional = scope.includes("provisional") && scope.includes("do not approve, reject or trust");
  const decided: Array<{ ordinal: number; action: string }> = [];
  const posted = (ordinal: number) =>
    page
      .waitForResponse(
        (response: Response) => response.request().method() === "POST" && /\/hitl\/reviews\/[^/]+\/findings\/decisions/.test(new URL(response.url()).pathname) && response.status() === 201,
        { timeout: 60_000 },
      )
      .then(() => ordinal);
  const settled = async (ordinal: number, action: string) => {
    await expect(region.getByTestId(`finding-current-${ordinal}`)).toContainText(SHOWN[action]!, { timeout: 30_000 });
    decided.push({ ordinal, action });
  };

  if (plan.kind === "confirm") {
    // Positive route: every listed finding is CONFIRMED, as it stands, through the UI. Nothing is dismissed,
    // corrected or parked as "needs info" to get past the gate.
    for (const ordinal of plan.ordinals) {
      if (ordinal >= findings) continue;
      const wait = posted(ordinal);
      await region.getByTestId(`finding-action-${ordinal}-CONFIRMED`).click();
      await wait;
      await settled(ordinal, "CONFIRMED");
    }
  } else if (plan.kind === "confirm-and-dismiss") {
    if (plan.confirm >= findings || plan.dismiss >= findings) {
      throw new Error(`INTEGRAL_FINDINGS_PLAN_NEEDS_MORE_FINDINGS: the plan decides ordinals ${plan.confirm} and ${plan.dismiss} but the panel shows ${findings} finding(s)`);
    }
    const wait = posted(plan.confirm);
    await region.getByTestId(`finding-action-${plan.confirm}-CONFIRMED`).click();
    await wait;
    await settled(plan.confirm, "CONFIRMED");
  } else if (findings > 0) {
    const wait = posted(0);
    await region.getByTestId("finding-action-0-CONFIRMED").click();
    await wait;
    await settled(0, "CONFIRMED");
  }
  const typed = async (ordinal: number, action: "DISMISSED" | "NEEDS_INFO" | "CORRECTION_PROPOSED", reason: string, replacement?: string) => {
    await region.getByTestId(`finding-action-${ordinal}-${action}`).click();
    const submit = region.getByTestId(`finding-submit-${ordinal}`);
    await expect(submit, "a decision other than Confirm cannot be recorded without its reason").toBeDisabled();
    await region.getByTestId(`finding-reason-${ordinal}`).fill(reason);
    if (action === "CORRECTION_PROPOSED") {
      await expect(submit, "a correction also needs its replacement text").toBeDisabled();
      await region.getByTestId(`finding-text-${ordinal}`).fill(replacement ?? "");
    }
    const wait = posted(ordinal);
    await submit.click();
    await wait;
    await settled(ordinal, action);
  };
  if (plan.kind === "confirm-and-dismiss") await typed(plan.dismiss, "DISMISSED", plan.dismissReason);
  if (plan.kind === "four-actions") {
    if (findings > 1) await typed(1, "DISMISSED", FINDING_TEXTS.dismissReason);
    if (findings > 2) await typed(2, "NEEDS_INFO", FINDING_TEXTS.needsInfoReason);
    if (findings > 3) await typed(3, "CORRECTION_PROPOSED", FINDING_TEXTS.correctionReason, FINDING_TEXTS.correctionText);
  }

  // A finding decision never decides the review. The final Approve
  // button may legitimately be DISABLED until every finding has been reviewed,
  // so its enabled state does not prove whether the review is still pending.
  // Observe the server-authoritative review status instead (GET only).
  const queue = await callApi(page, `/api/v1/hitl/queue?project_id=${options.projectId}&limit=200`);
  expect(queue.status, "the authentic review queue remains readable").toBe(200);
  const rows = itemsOf(queue.data).filter(
    (entry) => str(entry.item_id) === itemId && str(entry.row_id) === reviewRowId,
  );
  expect(rows.length, "the exact review row remains in the review queue").toBe(1);
  const reviewStillPending = new Set([
    "PENDING_REVIEW_REQUIRED",
    "PENDING_REVIEW_CONDITIONAL",
    "ESCALATED",
  ]).has(str(rows[0]?.current_status).toUpperCase());

  // Persistence: a full reload shows the very same decisions (they live in the ledger, not in client state).
  await page.reload();
  await expect(page.getByTestId("review-page")).toBeVisible({ timeout: 60_000 });
  region = regionOf(page.getByTestId(`review-item-${itemId}`));
  let persistedAfterReload = decided.length > 0;
  for (const { ordinal, action } of decided) {
    const shown = await region.getByTestId(`finding-current-${ordinal}`).textContent({ timeout: 30_000 }).catch(() => "");
    if (!(shown ?? "").includes(SHOWN[action]!)) persistedAfterReload = false;
  }
  // What is actually persisted, read back from the server (not from the client state).
  let artifactHash = "";
  let ledgerRevision: number | null = null;
  let persistedActions: Array<string | null> = [];
  if (reviewRowId) {
    const back = await readFindingsBack(page, reviewRowId);
    artifactHash = back.artifactHash;
    ledgerRevision = back.ledgerRevision;
    persistedActions = back.actions;
  }
  if (expected) {
    // Never a success with fewer decisions than the plan takes: that is the failure this guard exists for.
    const planned =
      plan.kind === "confirm"
        ? plan.ordinals.filter((o) => o < expected.findings).length
        : plan.kind === "confirm-and-dismiss"
          ? 2
          : Math.min(4, expected.findings);
    if (decided.length !== planned) {
      throw new Error(`INTEGRAL_FINDINGS_DECISIONS_INCOMPLETE: ${decided.length} of ${planned} planned decision(s) were taken through the UI (panel showed ${findings} finding(s), seed created ${expected.findings})`);
    }
    const stored = persistedActions.filter((a) => a !== null).length;
    if (stored !== planned) {
      throw new Error(`INTEGRAL_FINDINGS_NOT_PERSISTED: the ledger holds ${stored} decision(s) for review row ${reviewRowId}, ${planned} were taken`);
    }
  }
  return { surfaced: true, findings, decided, scopeStatesProvisional, reviewStillPending, persistedAfterReload, reviewRowId, artifactHash, ledgerRevision, persistedActions };
}

/** The review ROW id of a document's pending review (the findings routes are addressed to the row). */
export async function reviewRowIdOf(page: Page, projectId: string, documentId: string): Promise<string> {
  const document = (await listDocuments(page, projectId)).find((item) => item.id === documentId);
  const itemId = str(document?.review_item_id);
  const queue = await callApi(page, `/api/v1/hitl/queue?project_id=${projectId}&limit=200`);
  expect(queue.status, "review queue readable").toBe(200);
  const row = itemsOf(queue.data).find((item) => str(item.item_id) === itemId);
  const rowId = str(row?.row_id);
  if (!rowId) throw new Error(`INTEGRAL_NO_REVIEW_ROW: ${documentId} has no exact review row (item ${itemId})`);
  return rowId;
}

export interface ControlledSeed {
  evidenceClass: string;
  reviewRowId: string;
  artifactId: string;
  artifactHash: string;
  findings: number;
}

/**
 * NONPRODUCTION controlled candidate: the deterministic provider extracts no risks, so the pending candidate is
 * replaced -- by the product's governed correction (`propose_correction`) -- with one carrying five AUTHORED risks.
 * It writes the isolated test database of THIS run (never Clerk, never another tenant) and is NOT a real-AI result.
 */
export async function seedControlledFindings(tenantId: string, documentId: string): Promise<ControlledSeed> {
  const apiDir = path.resolve(process.cwd(), "..", "api");
  let lastError = "";
  for (let attempt = 0; attempt < 10; attempt += 1) {
    try {
      const out = execFileSync("python", ["-m", "scripts.seed_controlled_s5_findings", tenantId, documentId], {
        cwd: apiDir,
        env: { ...process.env, ENVIRONMENT: "test", C2PRO_AI_MOCK: "1" },
        encoding: "utf8",
        timeout: 120_000,
      });
      const report = JSON.parse(out.trim().split("\n").pop() ?? "{}") as Json;
      return {
        evidenceClass: str(report.evidence_class),
        reviewRowId: str(report.review_row_id),
        artifactId: str(report.artifact_id),
        artifactHash: str(report.artifact_hash),
        findings: Array.isArray(report.findings) ? report.findings.length : 0,
      };
    } catch (error) {
      const stdout = (error as { stdout?: string }).stdout ?? "";
      lastError = stdout.trim().split("\n").pop() || String(error);
      // The candidate is bound to its review a moment after the review appears: retry that precondition only.
      if (!/expected exactly one pending/.test(lastError)) break;
      await new Promise((resolve) => setTimeout(resolve, 3_000));
    }
  }
  throw new Error(`INTEGRAL_CONTROLLED_SEED_FAILED: ${lastError}`);
}

export interface ProjectGrantsReport {
  grantKind: string;
  grants: string[];
  enforcedTenants: string[];
}

/**
 * Owner decision D1 (nonproduction, isolated database of THIS run): the explicit grants step, run once the journey's
 * project exists. It never creates a Clerk identity: it grants the three review capabilities on THIS project to the
 * existing user of tenant A through the governed SQL function (actor, reason and audit event) and switches the two
 * synthetic tenants to `enforce` BEFORE any HITL operation. The single human of tenant A uses the documented, limited
 * single-person exception, so the grants are labelled SELF_GRANTED_NOT_INDEPENDENT. Fails closed on any refusal.
 */
export async function grantProjectAuthority(projectId: string): Promise<ProjectGrantsReport> {
  const apiDir = path.resolve(process.cwd(), "..", "api");
  try {
    const out = execFileSync("python", ["-m", "scripts.grant_integral_uat_project", projectId], {
      cwd: apiDir,
      env: { ...process.env, ENVIRONMENT: "test" },
      encoding: "utf8",
      timeout: 120_000,
    });
    const report = JSON.parse(out.trim().split("\n").pop() ?? "{}") as Json;
    return {
      grantKind: str(report.grant_kind),
      grants: Object.keys((report.grants as Json) ?? {}).sort(),
      enforcedTenants: Array.isArray(report.enforced_tenants) ? (report.enforced_tenants as string[]) : [],
    };
  } catch (error) {
    const stderr = (error as { stderr?: string }).stderr ?? "";
    throw new Error(`INTEGRAL_PROJECT_GRANTS_FAILED: ${stderr.trim().split("\n").pop() || String(error)}`, { cause: error });
  }
}

/** What the approval gate answered (S5-04). `status` 409 + `code` reconciliation_blocks_approval is a CORRECT refusal. */
export interface ApprovalAttempt {
  status: number;
  code: string;
  blockers: string[];
  derivations: string[];
}

/**
 * Press Approve (and confirm) on a review and report what the gate answered WITHOUT requiring success: used to
 * show that a candidate with unresolved or dismissed findings is refused, and that the refusal is a business 409.
 */
export async function attemptApproveThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string },
): Promise<ApprovalAttempt> {
  const { itemId, card } = await openReviewCard(page, recorder, options.projectId, options.documentId);
  const approve = card.getByTestId(`approve-${itemId}`);
  await expect(approve).toBeEnabled({ timeout: 120_000 });
  await approve.click();
  const dialog = page.getByRole("dialog", { name: /aprobar elemento de revisión/i });
  await expect(dialog).toBeVisible();
  const answered = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" && /\/hitl\/queue\/[^/]+\/approve/.test(new URL(response.url()).pathname),
    { timeout: 120_000 },
  );
  await dialog.getByRole("button", { name: /confirmar aprobación/i }).click();
  const response = await answered;
  const body = (await response.json().catch(() => ({}))) as Json;
  const detail = (body.detail && typeof body.detail === "object" ? body.detail : {}) as Json;
  const list = (value: unknown): string[] => (Array.isArray(value) ? value.map((v) => str(v)) : []);
  if (await dialog.isVisible().catch(() => false)) await page.keyboard.press("Escape");
  return { status: response.status(), code: str(detail.code), blockers: list(detail.blockers), derivations: list(detail.derivations) };
}

/** CONFIRM one more finding of the pending review through its card (UI only), waiting for the ledger write. */
export async function confirmFindingThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string; ordinal: number; expected?: ExpectedFindings },
): Promise<void> {
  const { itemId, card } = await openReviewCard(page, recorder, options.projectId, options.documentId);
  const region = card.getByRole("region", { name: "Hallazgos de este análisis" });
  if (options.expected) await awaitFindingsPanel(card, options.expected);
  else await expect(region).toBeVisible({ timeout: FINDINGS_PANEL_BUDGET_MS });
  const wait = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" && /\/hitl\/reviews\/[^/]+\/findings\/decisions/.test(new URL(response.url()).pathname) && response.status() === 201,
    { timeout: 60_000 },
  );
  await region.getByTestId(`finding-action-${options.ordinal}-CONFIRMED`).click();
  await wait;
  await expect(region.getByTestId(`finding-current-${options.ordinal}`)).toContainText(SHOWN.CONFIRMED!, { timeout: 30_000 });
  expect(itemId).not.toBe("");
}

/** The FINAL human act on a pending review: approve it (confirm dialog), through the review page. */
export async function approveThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string },
): Promise<HumanDecision> {
  const { itemId, card } = await openReviewCard(page, recorder, options.projectId, options.documentId);
  const approve = card.getByTestId(`approve-${itemId}`);
  await expect(approve).toBeEnabled({ timeout: 120_000 });
  await approve.click();
  const dialog = page.getByRole("dialog", { name: /aprobar elemento de revisión/i });
  await expect(dialog).toBeVisible();
  const approved = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" && /\/hitl\/queue\/[^/]+\/approve/.test(new URL(response.url()).pathname),
    { timeout: 120_000 },
  );
  await dialog.getByRole("button", { name: /confirmar aprobación/i }).click();
  return decisionFrom(await approved);
}

/** Open the document's review and REJECT it, with the reason typed in the dialog (UI only). */
export async function rejectThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string; reason: string },
): Promise<HumanDecision> {
  const { itemId, card } = await openReviewCard(page, recorder, options.projectId, options.documentId);
  const rejectAction = card.getByTestId(`reject-${itemId}`);
  await expect(rejectAction).toBeEnabled({ timeout: 120_000 });
  await rejectAction.click();
  const dialog = page.getByRole("dialog", { name: /rechazar elemento de revisión/i });
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole("button", { name: /confirmar rechazo/i });
  await expect(confirm, "a rejection cannot be confirmed without a reason").toBeDisabled();
  await dialog.getByLabel(/motivo del rechazo/i).fill(options.reason);
  await expect(confirm).toBeEnabled();
  const rejected = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" && /\/hitl\/queue\/[^/]+\/reject/.test(new URL(response.url()).pathname),
    { timeout: 120_000 },
  );
  await confirm.click();
  return decisionFrom(await rejected);
}

// ── structured-source trust (ADR-032): request on the Documents row, decide on the review card ──────────────
export interface StructuredTrustRequest {
  documentId: string;
  revisionId: string;
  artifactId: string;
  artifactVersion: number;
  artifactHash: string;
  reviewRowId: string;
  family: string;
  trustState: string;
  replayed: boolean;
  rowCount: number;
  contentDigest: string;
}

export interface StructuredTrustDecision {
  artifactId: string;
  artifactVersion: number;
  decision: string;
  trustState: string;
  reviewStatus: string;
  selfApproved: boolean;
  independent: boolean;
  replayed: boolean;
  eventId: string;
}

/**
 * Ask, from the document's own row, for a human trust decision on the CURRENT revision of a Budget/Schedule
 * (the button the product offers). The application answers with the PROPOSED candidate and its bound review and
 * leads the person to the review queue. Nothing is trusted by this step.
 */
export async function requestStructuredTrustThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string },
): Promise<StructuredTrustRequest> {
  await clickProjectTab(page, recorder, options.projectId, "documents", "DOCUMENTS_TAB_NOT_NAVIGABLE");
  await page.waitForURL(new RegExp(`/projects/${options.projectId}/documents`), { timeout: 30_000 });
  const row = page.getByTestId(`document-row-${options.documentId}`);
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.getByTestId("document-request-trust").click();
  const dialog = page.getByTestId("document-request-trust-dialog");
  await expect(dialog).toBeVisible();
  const created = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" &&
      /\/documents\/[^/]+\/revisions\/[^/]+\/trust-candidate$/.test(new URL(response.url()).pathname),
    { timeout: 120_000 },
  );
  await dialog.getByTestId("document-request-trust-confirm").click();
  const response = await created;
  expect(response.status(), await response.text().catch(() => "")).toBe(201);
  const body = (await response.json()) as Json;
  await expect(page.getByTestId("review-page"), "the request leads to the review queue").toBeVisible({ timeout: 60_000 });
  return {
    documentId: str(body.document_id),
    revisionId: str(body.revision_id),
    artifactId: str(body.artifact_id),
    artifactVersion: Number(body.artifact_version),
    artifactHash: str(body.artifact_hash),
    reviewRowId: str(body.review_row_id),
    family: str(body.family),
    trustState: str(body.trust_state),
    replayed: body.replayed === true,
    rowCount: Number(body.row_count),
    contentDigest: str(body.content_digest),
  };
}

/** APPROVE the structured-source candidate from its review card (the decision binds the exact id/version/hash). */
export async function approveStructuredTrustThroughUi(
  page: Page,
  options: { documentId: string },
): Promise<StructuredTrustDecision> {
  const approve = page.getByTestId(`approve-${options.documentId}`);
  await expect(approve, "the pending trust review of this source").toBeEnabled({ timeout: 60_000 });
  await approve.click();
  const dialog = page.getByRole("dialog", { name: /aprobar elemento de revisión/i });
  await expect(dialog).toBeVisible();
  const decided = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/structured-source-trust/decisions"),
    { timeout: 120_000 },
  );
  await dialog.getByRole("button", { name: /confirmar aprobación/i }).click();
  const response = await decided;
  expect(response.status(), await response.text().catch(() => "")).toBe(200);
  const body = (await response.json()) as Json;
  return {
    artifactId: str(body.artifact_id),
    artifactVersion: Number(body.artifact_version),
    decision: str(body.decision),
    trustState: str(body.trust_state),
    reviewStatus: str(body.review_status),
    selfApproved: body.self_approved === true,
    independent: body.independent === true,
    replayed: body.replayed === true,
    eventId: str(body.event_id),
  };
}

// ── the canonical WBS page, as a person reads it (S7) ───────────────────────────────────────────────────────
export interface WbsCanonicalView {
  baselineLabel: string;
  baselineRevision: string;
  approvalText: string;
  overviewCount: string;
  families: Record<"budget" | "schedule" | "technical", string>;
  structuredLinks: Array<{ family: string; locator: string; blobHash: string; href: string | null }>;
}

/**
 * Read what the WBS page (opened from the project's WBS tab) shows about the approved baseline, who approved it and
 * the three canonical links. Waits for the page to finish verifying: it never reads a "verifying" placeholder as a
 * result.
 */
export async function readWbsCanonicalView(page: Page): Promise<WbsCanonicalView> {
  await expect(page.getByTestId("s7-baseline-panel")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("s7-links-overview-count"), "the canonical links finished verifying").toBeVisible({
    timeout: 90_000,
  });
  const text = async (testId: string): Promise<string> =>
    ((await page.getByTestId(testId).first().textContent({ timeout: 30_000 })) ?? "").replace(/\s+/g, " ").trim();
  const structuredLinks: WbsCanonicalView["structuredLinks"] = [];
  for (const family of ["budget", "schedule"] as const) {
    const card = page.getByTestId(`s7-current-structured-link-${family}`);
    if ((await card.count()) === 0) continue;
    const body = ((await card.first().textContent()) ?? "").replace(/\s+/g, " ");
    structuredLinks.push({
      family,
      // textContent glues the next <p> ("Presupuesto!2Revision ..."): take exactly Sheet!row, nothing after it.
      locator: body.match(/Locator:\s*([^\s!]+!\d+)/)?.[1] ?? "",
      blobHash: body.match(/SHA-256\s*([0-9a-f]{64})/)?.[1] ?? "",
      href: await card.first().locator("a").first().getAttribute("href"),
    });
  }
  return {
    baselineLabel: await text("s7-baseline-label"),
    baselineRevision: (await page.getByTestId("s7-baseline-revision").count()) ? await text("s7-baseline-revision") : "",
    approvalText: (await page.getByTestId("s7-baseline-approval").count()) ? await text("s7-baseline-approval") : "",
    overviewCount: await text("s7-links-overview-count"),
    families: {
      budget: await text("s7-overview-budget"),
      schedule: await text("s7-overview-schedule"),
      technical: await text("s7-overview-technical"),
    },
    structuredLinks,
  };
}

// ── Health, Coherence ──────────────────────────────────────────────────────────────────────────────────────
export interface HealthRead {
  computedAt: string;
  compositeScore: number | null;
  compositeBand: string;
  assessments: Array<{ category: string; state: string }>;
}

export async function readHealth(page: Page, projectId: string): Promise<HealthRead | null> {
  const answer = await callApi(page, `/api/v1/projects/${projectId}/health`);
  if (answer.status !== 200) return null;
  const body = answer.data as {
    computed_at?: string;
    composite_score?: number | null;
    composite_band?: string;
    single_document_coverage?: { assessments?: Array<{ category: string; state: string }> } | null;
  };
  const assessments = body.single_document_coverage?.assessments ?? [];
  return {
    computedAt: body.computed_at ?? "",
    compositeScore: body.composite_score ?? null,
    compositeBand: body.composite_band ?? "",
    assessments: assessments
      .map((a) => ({ category: a.category, state: a.state }))
      .sort((a, b) => a.category.localeCompare(b.category)),
  };
}

export async function waitForSixDimensionHealth(page: Page, projectId: string): Promise<HealthRead> {
  return waitFor(
    page,
    "Health with six persisted assessments",
    async () => {
      const health = await readHealth(page, projectId);
      return health && health.assessments.length === 6 && new Set(health.assessments.map((a) => a.category)).size === 6
        ? health
        : null;
    },
    { timeoutMs: SETTLE_BUDGET_MS },
  );
}

export interface DashboardRead {
  globalScore: number | null;
  scoreVersion: string | null;
  scoreReason: string | null;
  missingDimensions: string[];
  subScores: Record<string, number | null>;
  methodologyVersion: string | null;
  trustedScore: number | null;
  pendingReviewCount: number;
  alertCount: number;
  documentCount: number;
  weights: Record<string, number>;
  evaluatedAt: string;
}

export async function readDashboard(page: Page, projectId: string): Promise<DashboardRead> {
  const answer = await callApi(page, `/api/v1/coherence/dashboard/${projectId}`);
  expect(answer.status, "persisted Coherence dashboard readable").toBe(200);
  const body = answer.data as Json & {
    sub_scores?: Record<string, number | null>;
    weights_used?: Record<string, number>;
    score_missing_dimensions?: string[] | null;
  };
  const sorted = <T>(record: Record<string, T> | undefined): Record<string, T> =>
    Object.fromEntries(Object.entries(record ?? {}).sort(([a], [b]) => a.localeCompare(b)));
  return {
    globalScore: typeof body.global_score === "number" ? body.global_score : null,
    scoreVersion: strOrNull(body.score_version),
    scoreReason: strOrNull(body.score_reason),
    missingDimensions: [...(body.score_missing_dimensions ?? [])].sort(),
    subScores: sorted(body.sub_scores),
    methodologyVersion: strOrNull(body.methodology_version),
    trustedScore: typeof body.trusted_score === "number" ? body.trusted_score : null,
    pendingReviewCount: typeof body.pending_review_count === "number" ? body.pending_review_count : 0,
    alertCount: typeof body.alert_count === "number" ? body.alert_count : 0,
    documentCount: typeof body.document_count === "number" ? body.document_count : 0,
    weights: sorted(body.weights_used),
    evaluatedAt: str(body.last_updated),
  };
}

export interface AlertRow {
  id: string;
  ruleCode: string;
  status: string;
  sourceClauseId: string | null;
  /** Pointers to the original Budget rows / Schedule activities the finding rests on (S4). */
  structuredSources: StructuredSourcePointer[];
}

export interface StructuredSourcePointer {
  family: string;
  documentId: string;
  revisionId: string;
  sourceLocator: string;
  blobSha256: string | null;
}

function pointersOf(raw: unknown): StructuredSourcePointer[] {
  const evidence = (raw ?? {}) as Json;
  const list = Array.isArray(evidence.structured_sources) ? (evidence.structured_sources as Json[]) : [];
  return list.map((item) => ({
    family: str(item.family),
    documentId: str(item.document_id),
    revisionId: str(item.revision_id),
    sourceLocator: str(item.source_locator),
    blobSha256: strOrNull(item.blob_sha256),
  }));
}

export async function readAlerts(page: Page, projectId: string): Promise<AlertRow[]> {
  const answer = await callApi(page, `/api/v1/alerts/projects/${projectId}`);
  expect(answer.status, "persisted Alerts readable").toBe(200);
  return itemsOf(answer.data)
    .map((row) => ({
      id: str(row.id),
      ruleCode: str(row.rule_code),
      status: str(row.status),
      sourceClauseId: strOrNull(row.source_clause_id),
      structuredSources: pointersOf(row.detection_evidence),
    }))
    .sort((a, b) => a.id.localeCompare(b.id));
}

// ── canonical WBS (governed change set, human-approved) ───────────────────────────────────────────────────
export interface WbsBaseline {
  changeSetId: string;
  baselineId: string;
  baselineNo: number;
  rootNodeId: string;
  childNodeId: string;
  treeDigest: string;
  selfApproved: boolean;
  approvalEventId: string;
}

async function must(page: Page, what: string, url: string, body: Json, ok: number[]): Promise<Json> {
  const answer = await callApi(page, url, "POST", body);
  if (!ok.includes(answer.status)) {
    throw new Error(`INTEGRAL_${what}: HTTP ${answer.status} ${JSON.stringify(answer.data).slice(0, 200)}`);
  }
  return answer.data as Json;
}

/** Draft → two nodes → submit → approve, all as the signed-in human through the governed-change API. */
export async function approveCanonicalWbs(page: Page, projectId: string): Promise<WbsBaseline> {
  const base = `/api/v1/projects/${projectId}/wbs-governance/change-sets`;
  const created = await must(
    page,
    "WBS_CREATE",
    base,
    { title: "Integral UAT canonical baseline", description: "Civil works and foundations, approved by the project owner." },
    [201],
  );
  const changeSetId = str(created.id);
  let revision = Number(created.revision);
  const add = async (name: string, code: string, parentId: string | null): Promise<string> => {
    const answer = await must(
      page,
      "WBS_ADD_NODE",
      `${base}/${changeSetId}/commands`,
      { expected_revision: revision, command: { type: "ADD_NODE", node: { name, code }, parent_id: parentId } },
      [200],
    );
    revision = Number(answer.revision);
    return str((answer.node_ids as string[])[0]);
  };
  const rootNodeId = await add("Civil works", "1", null);
  const childNodeId = await add("Foundations", "1.1", rootNodeId);
  const submitted = await must(page, "WBS_SUBMIT", `${base}/${changeSetId}/submit`, { expected_revision: revision }, [200]);
  const applied = await must(
    page,
    "WBS_APPROVE",
    `${base}/${changeSetId}/approve`,
    { expected_revision: Number(submitted.submitted_revision), expected_digest: str(submitted.submitted_digest) },
    [200],
  );
  return {
    changeSetId,
    baselineId: str(applied.baseline_id),
    baselineNo: Number(applied.baseline_no),
    rootNodeId,
    childNodeId,
    treeDigest: str(applied.tree_digest),
    selfApproved: applied.self_approved === true,
    approvalEventId: str(applied.event_id),
  };
}

// ── canonical source → WBS links (each one an explicit human approval) ────────────────────────────────────
export interface LinkAttempt {
  family: "budget" | "schedule" | "technical";
  status: number;
  eventId: string | null;
  detail: string;
}

export async function approveStructuredLink(
  page: Page,
  projectId: string,
  wbs: WbsBaseline,
  source: { family: "budget" | "schedule"; documentId: string; revisionId: string; blobHash: string; locator: string },
): Promise<LinkAttempt> {
  const answer = await callApi(page, `/api/v1/projects/${projectId}/structured-wbs/canonical-links`, "POST", {
    family: source.family,
    source_document_id: source.documentId,
    source_revision_id: source.revisionId,
    expected_blob_hash: source.blobHash,
    source_locator: source.locator,
    expected_wbs_baseline_id: wbs.baselineId,
    expected_wbs_node_id: wbs.childNodeId,
    approval: "APPROVE_CANONICAL_LINK",
    idempotency_key: `integral-${source.family}-${projectId}`.slice(0, 120),
    reason: `The project owner confirms the ${source.family} source row belongs to Foundations (integral UAT).`,
  });
  const body = answer.data as Json;
  return {
    family: source.family,
    status: answer.status,
    eventId: answer.status === 201 ? str(body.event_id) || null : null,
    detail: answer.status === 201 ? "approved" : JSON.stringify(answer.data).slice(0, 240),
  };
}

export async function approveTechnicalLink(
  page: Page,
  projectId: string,
  wbs: WbsBaseline,
  source: { documentId: string; revisionId: string; blobHash: string; section: string },
): Promise<LinkAttempt> {
  const document = await callApi(page, `/api/v1/documents/${source.documentId}?revision_id=${source.revisionId}`);
  if (document.status !== 200) {
    return { family: "technical", status: document.status, eventId: null, detail: "technical document unreadable" };
  }
  const clauses = ((document.data as { clauses?: Json[] }).clauses ?? []).filter((clause) => {
    const entities = clause.extracted_entities as { technical_requirement?: { source_section?: string } } | null;
    return (
      clause.extraction_model === "deterministic-technical-section-v1" &&
      clause.revision_id === source.revisionId &&
      entities?.technical_requirement?.source_section === source.section
    );
  });
  if (clauses.length !== 1) {
    return {
      family: "technical",
      status: 0,
      eventId: null,
      detail: `${clauses.length} eligible technical clause(s) for section ${source.section} on the trusted revision`,
    };
  }
  const root = `/api/v1/projects/${projectId}/technical-wbs`;
  const review = await callApi(page, `${root}/reviews`, "POST", {
    clause_id: str(clauses[0]!.id),
    expected_revision_id: source.revisionId,
    expected_blob_hash: source.blobHash,
    expected_wbs_baseline_id: wbs.baselineId,
    proposed_wbs_node_id: wbs.childNodeId,
    decision: "CONFIRMED_FOR_REVIEW",
    idempotency_key: `integral-technical-review-${projectId}`.slice(0, 120),
    reason: "The project owner confirms the requirement belongs to Foundations (integral UAT).",
  });
  if (review.status !== 201) {
    return { family: "technical", status: review.status, eventId: null, detail: JSON.stringify(review.data).slice(0, 240) };
  }
  const approved = await callApi(page, `${root}/canonical-links`, "POST", {
    review_event_id: str((review.data as Json).event_id),
    expected_wbs_baseline_id: wbs.baselineId,
    expected_wbs_node_id: wbs.childNodeId,
    approval: "APPROVE_CANONICAL_LINK",
    idempotency_key: `integral-technical-approval-${projectId}`.slice(0, 120),
    reason: "Explicit approval of the technical requirement to WBS relation (integral UAT).",
  });
  return {
    family: "technical",
    status: approved.status,
    eventId: approved.status === 201 ? str((approved.data as Json).event_id) || null : null,
    detail: approved.status === 201 ? "approved" : JSON.stringify(approved.data).slice(0, 240),
  };
}

export interface LinkView {
  eventId: string;
  family: string;
  state: string;
  baselineId: string;
  nodeId: string;
  documentId: string;
  revisionId: string;
  blobHash: string;
  locator: string;
  authority: string;
}

export async function readLinks(page: Page, projectId: string): Promise<LinkView[]> {
  const [structured, technical] = await Promise.all([
    callApi(page, `/api/v1/projects/${projectId}/structured-wbs/canonical-links`),
    callApi(page, `/api/v1/projects/${projectId}/technical-wbs/canonical-links`),
  ]);
  expect(structured.status, "structured links readable").toBe(200);
  expect(technical.status, "technical links readable").toBe(200);
  const views: LinkView[] = [];
  for (const row of (structured.data as Json[]) ?? []) {
    views.push({
      eventId: str(row.event_id),
      family: str(row.family),
      state: str(row.state),
      baselineId: str(row.wbs_baseline_id),
      nodeId: str(row.wbs_node_id),
      documentId: str(row.source_document_id),
      revisionId: str(row.source_revision_id),
      blobHash: str(row.source_blob_hash),
      locator: str(row.source_locator),
      authority: str(row.authority),
    });
  }
  for (const row of (technical.data as Json[]) ?? []) {
    views.push({
      eventId: str(row.event_id),
      family: "technical",
      state: str(row.state),
      baselineId: str(row.wbs_baseline_id),
      nodeId: str(row.wbs_node_id),
      documentId: str(row.technical_document_id),
      revisionId: str(row.technical_revision_id),
      blobHash: str(row.source_blob_hash),
      locator: str(row.source_section),
      authority: str(row.authority),
    });
  }
  return views.sort((a, b) => a.family.localeCompare(b.family));
}

// ── What Changed? and Current State around revision B ─────────────────────────────────────────────────────
export interface ChangeRead {
  changeEventId: string;
  sourceRevisionId: string;
  targetRevisionId: string;
  sourceBlobHash: string;
  targetBlobHash: string;
  changeCause: string | null;
  state: string;
  changeCount: number;
  mentionsAddedClause: boolean;
}

/**
 * What Changed? reached through the project tab: the application's own timeline and change detail, without a
 * reload. Judged against the committed A and B files by SHA-256 and by the clause B adds; the revision ids are the
 * application's own (compared with the ledger by the caller).
 */
export async function readWhatChanged(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; documentId: string; marker: string },
): Promise<ChangeRead> {
  const { projectId, documentId } = options;
  const timelines: TimelineItem[][] = [];
  const onTimeline = async (response: Response): Promise<void> => {
    if (response.request().method() !== "GET" || !response.ok()) return;
    if (!new RegExp(`/projects/${projectId}/timeline/?$`).test(new URL(response.url()).pathname)) return;
    try {
      timelines.push(((await response.json()) as { items: TimelineItem[] }).items);
    } catch {
      /* not a timeline body */
    }
  };
  page.on("response", onTimeline);
  try {
    await clickProjectTab(page, recorder, projectId, "changes", "WHAT_CHANGED_TAB_NOT_NAVIGABLE");
    await page.waitForURL(new RegExp(`/projects/${projectId}/(?:schedule/)?changes(?:[/?#]|$)`), { timeout: 30_000 });
    const latest = (): TimelineItem | undefined =>
      timelines.at(-1)?.find((item) => item.event_type === "revision.changed" && item.document_id === documentId);
    await waitFor(page, "the revision change appears on What Changed", async () => latest() ?? null, { timeoutMs: 180_000, intervalMs: 2_000 });
    const change = latest()!;
    const targetRevisionId = str(change.provenance.target_revision_id);
    const card = page.getByTestId(`change-item-${change.event_id}`);
    await expect(card).toBeVisible({ timeout: 30_000 });
    const detailResponse = page.waitForResponse(
      (response: Response) =>
        response.request().method() === "GET" &&
        new RegExp(`/projects/${projectId}/documents/${documentId}/changes/${targetRevisionId}/?$`).test(new URL(response.url()).pathname),
      { timeout: 60_000 },
    );
    await card.getByRole("link", { name: /ver antes, después y alertas/i }).click();
    const detail = (await (await detailResponse).json()) as ChangeDetail;
    await expect(page.getByTestId("change-detail-page")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("Evidencia de origen no disponible")).toHaveCount(0);
    return {
      changeEventId: change.event_id,
      sourceRevisionId: str(change.provenance.source_revision_id),
      targetRevisionId,
      sourceBlobHash: str(detail.provenance?.source_blob_hash),
      targetBlobHash: str(detail.provenance?.target_blob_hash),
      changeCause: detail.change_cause,
      state: change.state,
      changeCount: detail.changes.length,
      mentionsAddedClause: JSON.stringify(detail.changes).toLowerCase().includes(options.marker.toLowerCase()),
    };
  } finally {
    page.off("response", onTimeline);
  }
}

export interface CurrentStateDocument {
  filename: string;
  lifecycle: string;
  trustedRevision: { revision_id: string; blob_hash: string } | null;
  pendingRevision: { revision_id: string; blob_hash: string } | null;
}

/** The Current State report, regenerated through the Report tab; returns what it says about each document. */
export async function readCurrentState(
  page: Page,
  recorder: Pj01RunRecorder,
  projectId: string,
): Promise<CurrentStateDocument[]> {
  await clickProjectTab(page, recorder, projectId, "report", "REPORT_TAB_NOT_NAVIGABLE");
  await page.waitForURL(new RegExp(`/projects/${projectId}/report`), { timeout: 30_000 });
  const regenerate = page.getByRole("button", { name: /^regenerate$/i });
  await expect(regenerate).toBeEnabled({ timeout: 120_000 });
  const answered = page.waitForResponse(
    (response: Response) =>
      response.request().method() === "GET" &&
      response.ok() &&
      new RegExp(`/projects/${projectId}/reports/current-state/?$`).test(new URL(response.url()).pathname),
    { timeout: 120_000 },
  );
  await regenerate.click();
  const report = (await (await answered).json()) as {
    sections?: { documents?: { data?: { items?: Json[] } } };
  };
  return (report.sections?.documents?.data?.items ?? []).map((item) => ({
    filename: str(item.filename),
    lifecycle: str(item.lifecycle_status),
    trustedRevision: (item.trusted_revision as CurrentStateDocument["trustedRevision"]) ?? null,
    pendingRevision: (item.pending_revision as CurrentStateDocument["pendingRevision"]) ?? null,
  }));
}
