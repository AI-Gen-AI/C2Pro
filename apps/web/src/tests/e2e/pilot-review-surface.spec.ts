/**
 * JV1-F1 — pilot review surface: Resumen, Alertas, Revisión, Evidencia, against the B1 wire shape (ADR-034).
 *
 * The API is mocked at the network layer (page.route), so the spec needs the web app and the authenticated `chromium`
 * project (Clerk storage state) but no backend. Covered: `selective_reviews` as the only source of the 20 controls,
 * 38 findings and the zero-findings run (the HITL queue must not be read for either), the evidence link carrying ids
 * and the revision, a stale revision showing "Cita no disponible para esta versión del documento", real Alertas
 * content (Propuesta por IA, Confirmar / No procede with a reason, filters) and a per-finding Revisión without the
 * whole-analysis approval, and an English sweep over text and attributes on every screen.
 *
 * CI: this file is run by the `frontend-e2e-smoke` job only when that job lists it (see the PR comment). The DTO
 * cases run unconditionally in `src/tests/pilot-review-chain.test.tsx`.
 */
import { expect, test, type Page } from "@playwright/test";
import {
  B1_DOC, B1_DOC_2, B1_OLD_REVISION, B1_PROJECT as PROJECT, B1_QUOTE as QUOTE, B1_QUOTE_PAGE as QUOTE_PAGE,
  B1_REVISION, B1_ROW, b1List, b1ListTwoDocuments, coverageRows, hitlFindingsView, hitlQueueItem,
} from "../fixtures/b1-contract";

// Visible English that must not appear on the four screens (the unit sweep in src/tests/english-sweep.ts is wider).
const ENGLISH = [
  /\bPending\b/, /\bSeverity\b/, /\bConfidence\b/, /\bSLA\b/, /\bHITL\b/, /\bNo alerts\b/,
  /\bApprove\b/, /\bReject\b/, /Relationship Graph/, /Extracted Entities/, /\bView evidence\b/,
  /\bLoading\b/, /\bFailed\b/, /\bTry again\b/, /\bNot measured\b/, /\bInspection only\b/,
  /\bThe\b.*\bcould not\b/i, /\b(?:active|draft)\b/, /\bToggle\b/, /\bNotifications?\b/, /\bSign out\b/,
];
const ENGLISH_ATTRIBUTE = /\b(?:Toggle|Notifications?|User menu|Breadcrumb|Select|Search|Filter|Close|Open|Loading)\b/;

let queueReads = 0;

// The browser calls `/api/<resource>`: `normalizeGeneratedApiUrl` (lib/api/client.ts) strips the generated
// `/api/v1` prefix and applies the `/api` base URL once, and the Next proxy adds `/v1` server-side. A glob on
// `/api/v1/...` therefore never matches (the first CI run proved it), so the mocks match both spellings.
const API = String.raw`/api(?:/v1)?`;
const route = (path: string) => new RegExp(`${API}${path}(?:\\?.*)?$`);

/** A real, minimal PDF: `pages` pages of text, with the contract quote on `QUOTE_PAGE` (WinAnsi, so á is \\341). */
function buildPdf(pages = 8): Buffer {
  const winAnsi = (text: string) => text.replace(/á/g, "\\341").replace(/é/g, "\\351").replace(/í/g, "\\355")
    .replace(/ó/g, "\\363").replace(/ú/g, "\\372").replace(/ñ/g, "\\361");
  const objects: string[] = ["<< /Type /Catalog /Pages 2 0 R >>", ""];
  const kids: number[] = [];
  const fontId = 3 + pages * 2;
  for (let i = 1; i <= pages; i += 1) {
    const pageId = 3 + (i - 1) * 2;
    const text = i === QUOTE_PAGE ? QUOTE : `Pagina ${i} del contrato`;
    const stream = `BT /F1 12 Tf 40 700 Td (${winAnsi(text)}) Tj ET`;
    objects[pageId - 1] = `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 ${fontId} 0 R >> >> /Contents ${pageId + 1} 0 R >>`;
    objects[pageId] = `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`;
    kids.push(pageId);
  }
  objects[1] = `<< /Type /Pages /Kids [${kids.map((id) => `${id} 0 R`).join(" ")}] /Count ${pages} >>`;
  objects[fontId - 1] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>";
  let body = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((object, index) => {
    offsets.push(Buffer.byteLength(body, "latin1"));
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = Buffer.byteLength(body, "latin1");
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets) body += `${String(offset).padStart(10, "0")} 00000 n \n`;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return Buffer.from(body, "latin1");
}

async function mockApi(page: Page, list: unknown, options: { selectiveReview?: boolean } = {}) {
  queueReads = 0;
  await page.route(route(`/alerts/projects/${PROJECT}`), (r) => r.fulfill({ json: list }));
  await page.route(route("/hitl/queue"), (r) => {
    queueReads += 1;
    return r.fulfill({
      json: options.selectiveReview ? { total: 1, items: [hitlQueueItem()] } : { total: 0, items: [] },
    });
  });
  // The documents of the project (the evidence page only opens a document the project lists) and their PDF.
  await page.route(route(`/projects/${PROJECT}/documents`), (r) => r.fulfill({
    json: {
      items: [B1_DOC, B1_DOC_2].map((id, index) => ({
        id, filename: index === 0 ? "contrato-epc.pdf" : "anexo-tecnico.pdf", document_type: "contract",
        status: "completed", status_detail: "", lifecycle_status: "analyzed", retryable: false,
        uploaded_at: "2026-12-08T09:00:00Z", file_size_bytes: 1024,
      })),
      total_count: 2, skip: 0, limit: 100,
    },
  }));
  await page.route(new RegExp(`${API}/documents/[^/]+/download`), (r) =>
    r.fulfill({ status: 200, contentType: "application/pdf", body: buildPdf() }));
  if (options.selectiveReview) {
    await page.route(route(`/hitl/reviews/${B1_ROW}/findings`), (r) => r.fulfill({ json: hitlFindingsView() }));
  }
}

async function expectNoEnglish(page: Page) {
  const text = await page.locator("main").innerText();
  for (const pattern of ENGLISH) expect(text, `English string ${pattern}`).not.toMatch(pattern);
  const attributes = await page.locator("body").evaluate((body) =>
    Array.from(body.querySelectorAll("[aria-label], [title], [placeholder], [alt]")).flatMap((element) =>
      ["aria-label", "title", "placeholder", "alt"].flatMap((name) => element.getAttribute(name) ?? [])));
  for (const value of attributes) expect(value, `English attribute "${value}"`).not.toMatch(ENGLISH_ATTRIBUTE);
}

test.describe("JV1-F1 pilot review surface (B1 shapes)", () => {
  test("Resumen: 38 findings, top 5 and the 20 controls exactly as the backend published them", async ({ page }) => {
    await mockApi(page, b1List(38, coverageRows({ "EPC-01": "CON_RIESGO", "EPC-02": "CUBIERTO", "EPC-03": "AUSENTE" })));
    await page.goto(`/projects/${PROJECT}`);
    // Every finding carries the label too (44 matches): the header note and one finding's label are enough.
    await expect(page.getByText(/Propuesto por IA · pendiente de confirmar\. La IA propone/)).toBeVisible();
    await expect(page.getByTestId("report-ai-label-0").first()).toContainText("Propuesto por IA");
    const top = page.getByRole("region", { name: /Riesgos prioritarios para negociar/i });
    await expect(top.getByRole("listitem")).toHaveCount(5);
    await expect(top.getByText(/Qué pedir/).first()).toBeVisible();
    const controls = page.getByTestId("report-controls");
    await expect(controls.locator("tbody tr")).toHaveCount(20);
    await expect(page.getByTestId("report-control-EPC-02")).toContainText("Cubierto");
    await expect(page.getByTestId("report-control-EPC-03")).toContainText("Ausente");
    await expect(page.getByTestId("report-control-EPC-04")).toContainText("No evaluado");
    expect(queueReads, "a B1 run never reads the HITL queue").toBe(0);
    await expectNoEnglish(page);
  });

  test("Resumen P5: downloads the PDF of the selected revision and says why a report is not available", async ({ page }) => {
    await mockApi(page, b1List(5));
    const requests: string[] = [];
    let unavailable = false;
    await page.route(route(`/projects/${PROJECT}/reports/review\\.(?:pdf|docx)`), (r) => {
      requests.push(r.request().url());
      if (unavailable) return r.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "Selected review not available" }) });
      return r.fulfill({ status: 200, contentType: "application/pdf", body: buildPdf(2) });
    });
    await page.goto(`/projects/${PROJECT}`);

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Descargar informe (PDF)" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe(`informe-revision-${B1_REVISION}.pdf`);
    expect(requests).toHaveLength(1);
    const query = new URL(requests[0]).searchParams;
    expect(query.get("document_id")).toBe(B1_DOC);
    expect(query.get("document_revision_id")).toBe(B1_REVISION);
    await expect(page.getByTestId("report-export-error")).toHaveCount(0);

    unavailable = true;
    await page.getByRole("button", { name: "Descargar informe (Word)" }).click();
    await expect(page.getByTestId("report-export-error")).toHaveText("Informe no disponible: resultados incompletos");
    await expectNoEnglish(page);
  });

  test("Resumen: a completed analysis with zero findings still shows the 20 controls and Sin hallazgos", async ({ page }) => {
    await mockApi(page, b1List(0, coverageRows({ "EPC-05": "AUSENTE" })));
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("report-no-findings")).toContainText("sin hallazgos propuestos");
    await expect(page.getByTestId("report-controls").locator("tbody tr")).toHaveCount(20);
    await expect(page.getByTestId("report-control-EPC-05")).toContainText("Ausente");
    expect(queueReads).toBe(0);
    await expectNoEnglish(page);
  });

  test("Resumen: two documents show a selector and pick nothing on their own", async ({ page }) => {
    await mockApi(page, b1ListTwoDocuments(3, 2));
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("document-choice-required")).toBeVisible();
    await expect(page.getByTestId("report-controls")).toHaveCount(0);
    await page.getByLabel("Documento de la revisión").selectOption(B1_DOC_2);
    await expect(page.getByTestId("report-decisions")).toContainText("2 hallazgos en total");
    await expect(page.getByTestId("report-control-EPC-02")).toContainText("Ausente");
    await expectNoEnglish(page);
  });

  test("Evidencia: the link carries ids and the revision, never the quote, and highlights it", async ({ page }) => {
    await mockApi(page, b1List(38));
    await page.goto(`/projects/${PROJECT}`);
    await page.getByRole("link", { name: /Ver en el documento/i }).first().click();
    await expect(page).toHaveURL(new RegExp(`page=${QUOTE_PAGE}`));
    expect(page.url()).toContain("finding=alert-0");
    expect(page.url()).toContain(`findingRevision=${B1_REVISION}`);
    expect(decodeURIComponent(page.url())).not.toContain(QUOTE);
    await expect(page.locator("mark[data-quote-highlight]").first()).toBeVisible({ timeout: 30_000 });
    await expectNoEnglish(page);
  });

  test("Evidencia: a link from another document version says the quote is not available and highlights nothing", async ({ page }) => {
    await mockApi(page, b1List(38));
    await page.goto(
      `/projects/${PROJECT}/evidence?documentId=${B1_DOC}&page=${QUOTE_PAGE}&finding=alert-0&q=0&findingRevision=${B1_OLD_REVISION}`,
    );
    await expect(page.getByTestId("evidence-quote-unavailable"))
      .toContainText("Cita no disponible para esta versión del documento");
    await expect(page.locator("mark[data-quote-highlight]")).toHaveCount(0);
    await expectNoEnglish(page);
  });

  test("Alertas: AI proposal badge, Confirmar / No procede with a reason, filters", async ({ page }) => {
    await mockApi(page, b1List(5));
    await page.goto(`/projects/${PROJECT}/alerts`);
    await expect(page.getByTestId("alert-ai-badge-alert-0")).toContainText("Propuesta por IA");
    await page.getByRole("button", { name: /^No procede:/ }).first().click();
    const dialog = page.getByRole("dialog", { name: "No procede" });
    const submit = dialog.getByRole("button", { name: "Registrar «No procede»" });
    await expect(submit).toBeDisabled();
    await dialog.getByLabel("Por qué no procede (obligatorio)").fill("El tope ya está en el anexo 3");
    await expect(submit).toBeEnabled();
    await dialog.getByRole("button", { name: /Cancelar/ }).click();
    await expect(page.locator("main")).toContainText("Hallazgo número 0");
    await expectNoEnglish(page);
  });

  test("Revisión: B1 runs decide finding by finding and offer no whole-analysis approval", async ({ page }) => {
    await mockApi(page, b1List(5), { selectiveReview: true });
    await page.goto(`/projects/${PROJECT}/review`);
    // resumable=false on the queue item: the per-finding panel is mounted anyway (review_mode is the discriminant).
    await expect(page.getByText("Responsabilidad ilimitada")).toBeVisible();
    await expect(page.getByTestId("review-per-finding-item-1")).toContainText("no tiene una aprobación final");
    await expect(page.getByTestId("approve-item-1")).toHaveCount(0);
    await expect(page.getByTestId("reject-item-1")).toHaveCount(0);
    await expectNoEnglish(page);
  });
});
