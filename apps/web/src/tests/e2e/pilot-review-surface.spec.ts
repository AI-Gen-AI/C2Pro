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
const ROW = "11111111-1111-4111-8111-111111111111";
const DOC = "22222222-2222-4222-8222-222222222222";
const SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const;
const TYPES = ["RIESGO", "INCOHERENCIA", "AUSENCIA"] as const;
const QUOTE_PAGE = 7;
const QUOTE = "El Contratista responderá de los daños indirectos sin límite alguno";

function finding(i: number) {
  const severity = SEVERITIES[i % 4];
  return {
    ordinal: i,
    source_item_id: `item-${i}`,
    finding_id: `f-${i}`,
    risk: {
      title: `Hallazgo número ${i}`,
      description: `Descripción del hallazgo ${i}. Segunda frase.`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: TYPES[i % 3],
      epc_control_id: `EPC-${String((i % 20) + 1).padStart(2, "0")}`,
      negotiation_ask: `Pedir cambio ${i}`,
      source_quote: i === 0 ? QUOTE : `Cita ${i} del contrato`,
      page_number: i === 0 ? QUOTE_PAGE : (i % 30) + 1,
      verification_citations: [
        { text: i === 0 ? QUOTE : `Cita ${i} del contrato`, status: "VERIFIED_EXACT", actual_page: i === 0 ? QUOTE_PAGE : (i % 30) + 1 },
      ],
    },
    current: null,
    history: [],
  };
}

const FINDINGS = Array.from({ length: 38 }, (_, i) => finding(i));

const ENGLISH = [
  /\bPending\b/, /\bSeverity\b/, /\bConfidence\b/, /\bSLA\b/, /\bHITL\b/, /\bNo alerts\b/,
  /\bApprove\b/, /\bReject\b/, /Relationship Graph/, /Extracted Entities/, /\bView evidence\b/,
];

async function mockApi(page: Page) {
  await page.route("**/api/v1/hitl/reviews/*/findings*", (route) =>
    route.fulfill({ json: { review_row_id: ROW, findings: FINDINGS } }),
  );
  await page.route("**/api/v1/hitl/queue*", (route) =>
    route.fulfill({
      json: {
        total: 1,
        items: [
          {
            row_id: ROW,
            item_id: ROW,
            project_id: PROJECT,
            status: "pending",
            created_at: "2026-12-08T09:30:00Z",
            item_data: { document_id: DOC, document_filename: "contrato-epc.pdf" },
          },
        ],
      },
    }),
  );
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
    await page.getByRole("link", { name: /Ver evidencia/i }).first().click();
    await expect(page).toHaveURL(new RegExp(`page=${QUOTE_PAGE}`));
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
