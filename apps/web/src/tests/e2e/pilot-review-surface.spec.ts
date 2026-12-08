/**
 * JV1-F1 — pilot review surface: Resumen, Alertas, Revisión, Evidencia.
 *
 * The API is mocked at the network layer (page.route), so the spec needs the web app and the standard authenticated
 * `chromium` project (Clerk storage state) but no backend. 38 findings: the Resumen must show the top 5 CRITICA/ALTA,
 * a click on a finding must open Evidencia on its page with the quote highlighted, and none of the four screens may
 * show a known English UI string.
 */
import { expect, test, type Page } from "@playwright/test";

const PROJECT = "proj_pilot_001";
const DOC = "22222222-2222-4222-8222-222222222222";
const SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const;
const TYPES = ["RIESGO", "INCOHERENCIA", "AUSENCIA"] as const;
const QUOTE_PAGE = 7;
const QUOTE = "El Contratista responderá de los daños indirectos sin límite alguno";

function alertRow(i: number) {
  const severity = SEVERITIES[i % 4];
  const page = i === 0 ? QUOTE_PAGE : (i % 30) + 1;
  return {
    id: `alert-${i}`,
    project_id: PROJECT,
    tenant_id: "t1",
    rule_code: "GLOBAL_REVIEW",
    category: "contract",
    severity: severity.toLowerCase(),
    severity_status: "PROPOSED_UNVALIDATED",
    severity_proposed: severity.toLowerCase(),
    approval_status: "PENDING",
    status: "open",
    message: `Hallazgo número ${i}`,
    created_at: "2026-12-08T09:30:00Z",
    alert_metadata: {
      epc_control_id: `EPC-${String((i % 20) + 1).padStart(2, "0")}`,
      finding_type: TYPES[i % 3],
      negotiation_ask: `Pedir cambio ${i}`,
      severity_proposed: severity.toLowerCase(),
      severity_status: "PROPOSED_UNVALIDATED",
      finding_hash: `hash-${i}`,
      document_id: DOC,
      document_filename: "contrato-epc.pdf",
      description: `Descripción del hallazgo ${i}. Segunda frase.`,
      quotes: [{ text: i === 0 ? QUOTE : `Cita ${i} del contrato`, page, status: "VERIFIED_EXACT" }],
    },
  };
}

const ALERTS = Array.from({ length: 38 }, (_, i) => alertRow(i));

// Visible English that must not appear on the four screens (the unit sweep in src/tests/english-sweep.ts is wider).
const ENGLISH = [
  /\bPending\b/, /\bSeverity\b/, /\bConfidence\b/, /\bSLA\b/, /\bHITL\b/, /\bNo alerts\b/,
  /\bApprove\b/, /\bReject\b/, /Relationship Graph/, /Extracted Entities/, /\bView evidence\b/,
  /\bLoading\b/, /\bFailed\b/, /\bTry again\b/, /\bNot measured\b/, /\bInspection only\b/,
  /\bThe\b.*\bcould not\b/i, /\b(?:active|draft)\b/,
];

async function mockApi(page: Page) {
  await page.route("**/api/v1/alerts/projects/*", (route) => route.fulfill({ json: { items: ALERTS, total: ALERTS.length } }));
  await page.route("**/api/v1/hitl/queue*", (route) => route.fulfill({ json: { total: 0, items: [] } }));
}

async function expectNoEnglish(page: Page) {
  const text = await page.locator("main").innerText();
  for (const pattern of ENGLISH) expect(text, `English string ${pattern}`).not.toMatch(pattern);
}

test.describe("JV1-F1 pilot review surface", () => {
  test.beforeEach(async ({ page }) => mockApi(page));

  test("Resumen shows the top 5 critical/high findings", async ({ page }) => {
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByText(/Propuesto por IA · pendiente de confirmar/)).toBeVisible();
    const top = page.getByRole("region", { name: /Lo más importante/i });
    await expect(top.getByRole("listitem")).toHaveCount(5);
    await expect(top.getByText(/Qué pedir/).first()).toBeVisible();
    await expectNoEnglish(page);
  });

  test("clicking a finding opens Evidencia on its page with the quote highlighted", async ({ page }) => {
    await page.goto(`/projects/${PROJECT}`);
    await page.getByRole("link", { name: /Ver en el documento/i }).first().click();
    await expect(page).toHaveURL(new RegExp(`page=${QUOTE_PAGE}`));
    // Ids only: no contract text in the URL.
    expect(page.url()).toContain("finding=alert-0");
    expect(decodeURIComponent(page.url())).not.toContain(QUOTE);
    await expect(page.locator("mark[data-quote-highlight]").first()).toBeVisible({ timeout: 30_000 });
    await expectNoEnglish(page);
  });

  test("Alertas and Revisión carry no English UI strings", async ({ page }) => {
    for (const path of ["alerts", "review"]) {
      await page.goto(`/projects/${PROJECT}/${path}`);
      await expect(page.locator("main")).toBeVisible();
      await expectNoEnglish(page);
    }
  });
});
