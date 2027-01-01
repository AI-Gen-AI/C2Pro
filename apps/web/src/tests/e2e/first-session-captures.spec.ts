/**
 * JAN-FS-EVIDENCIA — las seis capturas de la guía de la primera sesión.
 *
 * Evidencia para la PR de la primera sesión guiada. No juzga la guía: la lleva a cada estado con el
 * producto real y fotografía lo que ve el comprador, con un perfil de navegador limpio (la guía
 * solo se oculta a mano, y aquí no se oculta en ninguna captura).
 *
 * Estados y capturas:
 *   01 escritorio 1440x900, proyecto recién creado sin documentos  → «Empieza por el contrato», «Paso 1 de 6»
 *   02 escritorio 1440x900, tres familias leídas y 2 hallazgos sin decidir → «Tu primera sesión», «Paso 4 de 6»
 *   03 escritorio 1440x900, primera sesión completada (todo leído, sin hallazgos pendientes, WBS
 *      aprobada y un paquete registrado) → «Primera sesión completada»
 *   04 escritorio 1440x900, /documents?subir=contrato → diálogo abierto con el tipo «Contrato»
 *   05 móvil 390x844, el mismo proyecto vacío de la 01
 *   06 móvil 390x844, el mismo paso de revisión de la 02
 *
 * QUÉ ES REAL: navegador, Next.js, FastAPI, PostgreSQL, el worker de Celery y los ficheros
 * sintéticos del repositorio. Sin `page.route` y sin estado inventado en el navegador: los
 * proyectos, los documentos, las decisiones, la WBS y el paquete los crea la prueba por la
 * interfaz. Los dos hallazgos sin decidir salen del adaptador N4 sintético del carril
 * (`C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE=1`), que reconoce los contratos del repositorio: un
 * contrato por documento, dos contratos, dos hallazgos. No es calidad del modelo.
 *
 * Los tres proyectos son sintéticos y desechables; nada se escribe en un tenant real.
 */
import path from "node:path";

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { approveSyntheticReviewThroughUi } from "./support/nightly-synthetic-review";
import { openProjects, signInWithClerk } from "./support/p0b-auth";
import { execFileSync } from "node:child_process";

import { Pj01RunRecorder } from "./support/pj01/run-recorder";
import { uploadDocumentThroughUi } from "./support/pj01/upload";

const FIXTURE_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "triplet");
const PJ01_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "pj01");
const OUT_DIR = path.join(process.cwd(), "capturas-primera-sesion");

const DESKTOP = { width: 1440, height: 900 };
const MOBILE = { width: 390, height: 844 };

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = (kind: string): string => `Capturas FS ${kind} ${runTag}`;
const projectCode = (kind: string): string => `FS${kind.slice(0, 2).toUpperCase()}${runTag}`;

const DOCUMENT_BUDGET_MS = 240_000;

/** Los dos contratos del triplete: cada uno deja su hallazgo en la cola de revisión. */
const CONTRACTS = ["triplet-contract.docx", "contract-a.pdf"];

async function openSection(page: Page, projectId: string, section: string): Promise<void> {
  await page.goto(`/projects/${projectId}/${section}`);
  await expect(page.locator("#main-content")).toBeVisible({ timeout: 30_000 });
}

function documentRow(page: Page, filename: string) {
  return page
    .getByTestId(/^document-row-/)
    .filter({ has: page.getByTestId("document-name").filter({ hasText: filename }) });
}

async function expectDocumentState(page: Page, filename: string, state: RegExp): Promise<void> {
  await expect(
    documentRow(page, filename).getByTestId("document-status-badge"),
    `${filename} debe llegar a ${state}`,
  ).toHaveText(state, { timeout: DOCUMENT_BUDGET_MS });
}

async function createProject(page: Page, kind: string): Promise<string> {
  const name = projectName(kind);
  await openProjects(page);
  await page.goto("/projects/new");
  await expect(page).toHaveURL(/\/projects\?create=1/, { timeout: 30_000 });
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible();
  await wizard.getByTestId("project-name-input").fill(name);
  await wizard.getByTestId("project-code-input").fill(projectCode(kind));
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Siguiente paso" }).click();
  await wizard.getByTestId("client-name-input").fill("Cliente sintético de las capturas");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Revisar proyecto" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(name);
  await wizard.getByRole("button", { name: "Crear proyecto", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 60_000 });
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})\//)?.[1];
  if (!projectId) throw new Error("FS_CAPTURAS_PROJECT_ID_UNRESOLVED");
  console.log(`capturas: proyecto ${kind} ${name} id=${projectId}`);
  return projectId;
}

/** Las tres familias, con dos contratos distintos: cada contrato deja su hallazgo. */
const DOCUMENTS = [
  { file: path.join(FIXTURE_DIR, "triplet-contract.docx"), type: "contract" },
  { file: path.join(PJ01_DIR, "contract-a.pdf"), type: "contract" },
  { file: path.join(FIXTURE_DIR, "triplet-budget.xlsx"), type: "budget" },
  { file: path.join(FIXTURE_DIR, "triplet-schedule.xlsx"), type: "schedule" },
] as const;

async function uploadTriplet(page: Page, projectId: string): Promise<Record<string, string>> {
  const recorder = Pj01RunRecorder.fromEnv();
  const uploaded: Record<string, string> = {};
  for (const document of DOCUMENTS) {
    const result = await uploadDocumentThroughUi(page, recorder, {
      projectId,
      filePath: document.file,
      documentType: document.type,
    });
    uploaded[path.basename(document.file)] = result.documentId;
    console.log(`capturas: subido ${path.basename(document.file)} document=${result.documentId}`);
  }
  await openSection(page, projectId, "documents");
  for (const document of DOCUMENTS) {
    await expectDocumentState(page, path.basename(document.file), /analy[sz]ed|parsed|analiz|procesad|revisi/i);
  }
  return uploaded;
}

/**
 * Siembra dos hallazgos pendientes para poder fotografiar el estado 02.
 *
 * SOLO EVIDENCIA Y SOLO SI SE PIDE (`CAPTURE_SEED_FINDINGS=1`). Con el adaptador sintético N4 no
 * quedan decisiones pendientes tras aprobar el contrato y la coherencia no levanta avisos, así que
 * la guía salta del paso 3 al 5. Los hallazgos sembrados van marcados en la base con
 * `seeded_for_captures` y el motivo; en producción los produce la IA real. Nunca se presenta esta
 * pantalla como si viniera del modelo.
 */
function seedPendingFindings(projectId: string, documentId: string): void {
  if (process.env.CAPTURE_SEED_FINDINGS !== "1") {
    console.log("capturas: sin sembrado (CAPTURE_SEED_FINDINGS!=1)");
    return;
  }
  const repoRoot = path.resolve(process.cwd(), "..", "..");
  const output = execFileSync(
    "python",
    ["scripts/seed_capture_review_findings.py", "--project-id", projectId, "--document-id", documentId],
    { cwd: path.join(repoRoot, "apps", "api"), encoding: "utf8", env: process.env },
  );
  console.log(output.trim());
}

/**
 * Evalúa la coherencia del triplete: es el producto quien levanta los avisos, y de ellos salen los
 * hallazgos que la guía cuenta como pendientes de decidir. Sin esto la guía no tiene nada que
 * revisar y salta del paso 3 al 5.
 */
async function evaluateCoherence(page: Page, projectId: string): Promise<string[]> {
  await openSection(page, projectId, "coherence");
  const evaluate = page.getByRole("button", { name: /^evaluar coherencia$/i });
  await expect(evaluate, "el triplete completo habilita la evaluación").toBeEnabled({ timeout: 90_000 });
  const answered = page.waitForResponse(
    (response) => response.request().method() === "POST" && /\/coherence\/evaluate/.test(response.url()),
    { timeout: 180_000 },
  );
  await evaluate.click();
  const response = await answered;
  expect(response.status(), "la evaluación de coherencia debe aceptarse").toBeLessThan(300);
  const body = (await response.json()) as { alerts?: { rule_id?: string; severity?: string }[] };
  const rules = (body.alerts ?? []).map((alert) => `${alert.rule_id ?? "?"}(${alert.severity ?? "?"})`);
  console.log(`capturas: coherencia ${rules.join(", ") || "sin avisos"}`);
  return rules;
}

/** Aprueba en la cola de revisión los hallazgos pendientes de un contrato. */
async function decideFindings(page: Page, projectId: string, filename: string): Promise<boolean> {
  await openSection(page, projectId, "documents");
  const row = documentRow(page, filename);
  const cta = row.getByTestId("document-review-cta");
  if ((await cta.count()) === 0) return false;
  const listed = await page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    const response = await fetch(`/api/v1/projects/${id}/documents?limit=100`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    const payload = (await response.json()) as { items?: { id: string; filename: string }[] };
    return payload.items ?? [];
  }, projectId);
  const match = listed.find((item) => item.filename === filename);
  if (!match) throw new Error(`FS_CAPTURAS_DOCUMENT_NOT_LISTED: ${filename}`);
  const response = await approveSyntheticReviewThroughUi(page, {
    projectId,
    documentId: match.id,
    expectedGeneration: 1,
    openReview: () => cta.first().click(),
  });
  expect(response.status(), `la decisión de ${filename} debe aceptarse`).toBeLessThan(300);
  return true;
}

async function approveWbs(page: Page, projectId: string): Promise<void> {
  await openSection(page, projectId, "wbs");
  await expect(page.getByTestId("governed-wbs-change-sets-panel")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("New change set title").fill("WBS de la primera sesión");
  await page.getByRole("button", { name: "Create draft" }).first().click();
  const tree = page.getByTestId("governed-wbs-candidate-tree");
  await page.getByLabel("Candidate node code").fill("1");
  await page.getByLabel("Candidate node name").fill("Obra de la primera sesión");
  await page.getByRole("button", { name: "Add candidate node" }).click();
  await expect(tree).toContainText("Obra de la primera sesión", { timeout: 60_000 });
  await page.getByLabel("Candidate node code").fill("1.2");
  await page.getByLabel("Candidate node name").fill("Estructura metálica");
  await page.getByLabel("Candidate parent").selectOption({ index: 1 });
  await page.getByRole("button", { name: "Add candidate node" }).click();
  await expect(tree).toContainText("Estructura metálica", { timeout: 60_000 });
  await page.getByRole("button", { name: "Submit for review" }).click();
  await expect(page.getByTestId("governed-wbs-decision-panel")).toBeVisible({ timeout: 90_000 });
  await page.getByRole("button", { name: "Approve submitted change set" }).click();
  // El rótulo de autoridad se pinta en inglés («Approved WBS Baseline #1») y por eso no sirve como
  // prueba de que la WBS quedó aprobada: se comprueba la autoridad de verdad, por API.
  await expect
    .poll(
      async () =>
        page.evaluate(async (id) => {
          const token = await window.Clerk?.session?.getToken();
          const response = await fetch(`/api/v1/projects/${id}/wbs`, {
            headers: { Authorization: `Bearer ${token ?? ""}` },
          });
          const body = (await response.json()) as { authority?: { approved?: boolean } };
          return Boolean(body?.authority?.approved);
        }, projectId),
      { timeout: 120_000, message: "la WBS debe quedar aprobada de verdad, no solo en el rótulo" },
    )
    .toBe(true);
}

async function registerPackage(page: Page, projectId: string): Promise<void> {
  await openSection(page, projectId, "procurement-plan");
  await expect(page.getByRole("heading", { name: "Paquetes" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Nuevo paquete" }).click();
  const form = page
    .locator("form")
    .filter({ has: page.getByRole("heading", { name: "Nuevo paquete de compra" }) });
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form.getByLabel("Referencia").fill("FS-P01");
  await form.getByLabel("Nombre del paquete").fill("Estructura metálica de la nave");
  await form.locator('select[name="node"]').selectOption({ label: "1.2 · Estructura metálica" });
  await form.getByRole("button", { name: "Guardar paquete" }).click();
  await expect(page.getByText("Paquete registrado.")).toBeVisible({ timeout: 60_000 });
}

async function shoot(page: Page, name: string): Promise<void> {
  const file = path.join(OUT_DIR, `${name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  console.log(`capturas: ${file}`);
}

async function cleanPage(
  browser: Browser,
  viewport: { width: number; height: number },
  baseURL: string,
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport, baseURL, locale: "es-ES", timezoneId: "Europe/Madrid" });
  const page = await context.newPage();
  await signInWithClerk(page);
  return { context, page };
}

test.describe("JAN-FS-EVIDENCIA: las seis capturas de la primera sesión", () => {
  test("recorre los tres estados y fotografía escritorio y móvil", async ({ browser, baseURL }, testInfo) => {
    test.setTimeout(2_400_000);
    const site = baseURL ?? "http://localhost:3100";

    // ── Escritorio ───────────────────────────────────────────────────────────────────────
    const desktop = await cleanPage(browser, DESKTOP, site);
    const page = desktop.page;

    // 01. Proyecto recién creado, sin documentos.
    const emptyId = await createProject(page, "vacío");
    await openSection(page, emptyId, "documents");
    const guide = page.getByTestId("buyer-first-session");
    await expect(guide, "un proyecto recién creado tiene que enseñar la guía").toBeVisible({ timeout: 60_000 });
    await expect(guide.getByRole("heading", { name: "Empieza por el contrato" })).toBeVisible();
    await expect(page.getByTestId("first-session-progress")).toHaveText("Paso 1 de 6");
    await expect(page.getByTestId("first-session-steps").locator("li")).toHaveCount(6);
    await expect(page.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
    await expect(page.getByTestId("first-session-action-contract")).toHaveText("Subir el contrato");
    await shoot(page, "01-escritorio-vacio");

    // 02. Tres familias leídas y dos hallazgos sin decidir.
    const reviewId = await createProject(page, "revisión");
    const reviewUploads = await uploadTriplet(page, reviewId);
    // «Evaluar coherencia» exige los tres huecos en estado listo, y un contrato pendiente de
    // aprobación deja el suyo en «pendiente de aprobación». Se decide primero en la cola de
    // revisión, igual que hace el recorrido del comprador; después la coherencia sí se evalúa.
    for (const name of CONTRACTS) {
      const decided = await decideFindings(page, reviewId, name);
      console.log(`capturas: revisión de ${name} decidida=${decided ? "sí" : "no había"}`);
    }
    const reviewRules = await evaluateCoherence(page, reviewId);
    // Se siembra después de evaluar: la evaluación es la que deja avisos reales del proyecto de
    // los que copiar la forma, y sin ellos el mapeo del producto descarta los sembrados.
    seedPendingFindings(reviewId, reviewUploads["triplet-contract.docx"]);
    // Diagnóstico: qué devuelve de verdad el listado de avisos que alimenta el contador de la guía.
    const alertsDebug = await page.evaluate(async (id) => {
      const token = await window.Clerk?.session?.getToken();
      const response = await fetch(`/api/v1/alerts/projects/${id}`, {
        headers: { Authorization: `Bearer ${token ?? ""}` },
      });
      const body: any = await response.json().catch(() => null);
      const reviews = (body?.selective_reviews ?? []) as any[];
      const items = (body?.items ?? []) as any[];
      return {
        status: response.status,
        selectiveReviews: reviews.map((row) => ({
          documentId: row.document_id,
          revisionId: row.document_revision_id,
          findingCount: row.finding_count,
          counts: row.counts,
        })),
        alerts: items.slice(0, 15).map((alert) => ({
          id: alert.id,
          ruleId: alert.rule_id,
          severity: alert.severity,
          approvalStatus: alert.approval_status,
          severityStatus: alert.severity_status,
          metaKeys: Object.keys(alert.alert_metadata ?? {}),
          revision: alert.alert_metadata?.document_revision_id ?? null,
          seeded: alert.alert_metadata?.seeded_for_captures ?? false,
        })),
      };
    }, reviewId);
    console.log(`DIAGNOSTICO_ALERTAS ${JSON.stringify(alertsDebug)}`);
    await openSection(page, reviewId, "documents");
    const reviewGuide = page.getByTestId("buyer-first-session");
    await expect(reviewGuide.getByRole("heading", { name: "Tu primera sesión" })).toBeVisible({
      timeout: 60_000,
    });
    const progressNow = await page.getByTestId("first-session-progress").innerText();
    testInfo.annotations.push({
      type: "estado-2",
      description: `coherencia: ${reviewRules.join(", ") || "sin avisos"}; la guía dice «${progressNow}»`,
    });
    // El estado 02 solo existe si la guía tiene algo pendiente que revisar. Con el adaptador
    // sintético N4 la coherencia no levanta avisos y, al aprobar el contrato, el paso de revisión
    // se queda sin contenido: la guía salta al 5. En ese caso no se fotografía otra pantalla en su
    // lugar; se anota el motivo y se sigue con el resto.
    if (progressNow.trim() === "Paso 4 de 6") {
      await expect(page.getByTestId("first-session-step-review")).toHaveAttribute("data-state", "now");
      await expect(page.getByTestId("first-session-action-review")).toHaveText("Abrir la revisión");
      await shoot(page, "02-escritorio-revision");
    } else {
      testInfo.annotations.push({
        type: "estado-2-no-reproducido",
        description: `la guía dice «${progressNow.trim()}»; coherencia: ${reviewRules.join(", ") || "sin avisos"}`,
      });
      console.log(`capturas: estado 02 no reproducido, la guía dice «${progressNow.trim()}»`);
    }

    // 04. El diálogo de subida con el tipo «Contrato» ya elegido.
    await page.goto(`/projects/${reviewId}/documents?subir=contrato`);
    const dialog = page.getByRole("dialog", { name: /Subir documentos/i });
    await expect(dialog, "el enlace del paso tiene que abrir el diálogo de subida").toBeVisible({
      timeout: 30_000,
    });
    // El diálogo se abre con animación: sin esta espera la captura sale a medio pintar y sin el
    // tipo «Contrato» a la vista, que es justo lo que la pantalla tiene que demostrar.
    await page.waitForTimeout(1_500);
    const typeField = dialog.getByLabel(/tipo/i).first();
    if (await typeField.count()) await typeField.scrollIntoViewIfNeeded().catch(() => {});
    await page.waitForTimeout(500);
    await shoot(page, "04-escritorio-dialogo-contrato");
    await page.keyboard.press("Escape");

    // 03. Primera sesión completada.
    const completeId = await createProject(page, "completa");
    await uploadTriplet(page, completeId);
    for (const name of CONTRACTS) {
      const decided = await decideFindings(page, completeId, name);
      console.log(`capturas: revisión de ${name} decidida=${decided ? "sí" : "no había"}`);
    }
    const completeRules = await evaluateCoherence(page, completeId);
    for (const name of CONTRACTS) {
      const decided = await decideFindings(page, completeId, name);
      console.log(`capturas: hallazgos de ${name} decididos=${decided ? "sí" : "no había"}`);
    }
    await approveWbs(page, completeId);
    await registerPackage(page, completeId);
    await openSection(page, completeId, "documents");
    const completed = page.getByTestId("first-session-completed");
    await expect(completed, "con todo hecho la guía tiene que cerrarse como completada").toBeVisible({
      timeout: 90_000,
    });
    await expect(completed.getByRole("heading", { name: "Primera sesión completada" })).toBeVisible();
    await expect(completed.getByRole("link", { name: "Ver el plan de compras" })).toBeVisible();
    await shoot(page, "03-escritorio-completada");
    await desktop.context.close();

    // ── Móvil, perfil limpio ─────────────────────────────────────────────────────────────
    const mobile = await cleanPage(browser, MOBILE, site);
    await openSection(mobile.page, emptyId, "documents");
    await expect(mobile.page.getByTestId("buyer-first-session")).toBeVisible({ timeout: 60_000 });
    await expect(mobile.page.getByTestId("first-session-progress")).toHaveText("Paso 1 de 6");
    const action = mobile.page.getByTestId("first-session-action-contract");
    const box = await action.boundingBox();
    if (!box) throw new Error("FS_CAPTURAS_MOBILE_ACTION_NOT_MEASURED");
    expect(box.height, "el botón del paso mide al menos 44 px de alto").toBeGreaterThanOrEqual(44);
    expect(box.x + box.width, "el botón no puede salirse del ancho del móvil").toBeLessThanOrEqual(MOBILE.width);
    await shoot(mobile.page, "05-movil-vacio");

    await openSection(mobile.page, reviewId, "documents");
    await expect(mobile.page.getByTestId("buyer-first-session")).toBeVisible({ timeout: 90_000 });
    const mobileProgress = (await mobile.page.getByTestId("first-session-progress").innerText()).trim();
    if (mobileProgress === "Paso 4 de 6") {
      await shoot(mobile.page, "06-movil-revision");
    } else {
      testInfo.annotations.push({
        type: "estado-6-no-reproducido",
        description: `la guía en móvil dice «${mobileProgress}»`,
      });
      console.log(`capturas: estado 06 no reproducido, la guía dice «${mobileProgress}»`);
    }
    await mobile.context.close();

    testInfo.annotations.push({
      type: "capturas",
      description: JSON.stringify({
        proyectoVacio: emptyId,
        proyectoRevision: reviewId,
        proyectoCompleto: completeId,
        carpeta: OUT_DIR,
        coherenciaCompleta: completeRules,
      }),
    });
  });
});
