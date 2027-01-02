/**
 * M-5b — El recorrido del comprador desde un PROYECTO VACÍO.
 *
 * El criterio de aceptación de Dirección para enero: un comprador que entra sin nada creado
 * llega, con sus propios documentos y sin ayuda, hasta el plan de compras con datos derivados.
 * Esta prueba hace exactamente ese camino, en el orden en que lo hace una persona:
 *
 *   1. entra con Clerk;
 *   2. crea el proyecto en el asistente;
 *   3. sube el contrato sintético y lo manda a revisión humana;
 *   4. aprueba el contrato en la cola de revisión (HITL);
 *   5. sube el presupuesto y el cronograma sintéticos y espera a que se procesen;
 *   6. evalúa la coherencia del triplete;
 *   7. carga su WBS, la envía a aprobación y la aprueba;
 *   8. registra un paquete de compra enlazado a un nodo de esa WBS;
 *   9. lee el plan de compras con lo que el producto puede derivar de verdad.
 *
 * QUÉ ES REAL: el navegador, Next.js, FastAPI, PostgreSQL, el worker, los ficheros sintéticos de
 * `test-data/triplet` y `test-data/jan-p0`, y cada petición entre ellos. No hay `page.route` ni
 * ningún resultado precargado: el proyecto lo crea la prueba por la interfaz y los documentos los
 * sube la prueba por la misma pantalla que el cliente. Nada del estado que se demuestra viene de un
 * sembrado.
 *
 * QUÉ NO PRUEBA: que el proveedor de IA acierte. Con `C2PRO_AI_MOCK=1` el pipeline no llama a
 * ningún modelo; el adaptador sintético del Nightly (`C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE=1`)
 * devuelve un hallazgo determinista para que la revisión humana exista y se pueda aprobar. La
 * puerta de egreso real solo se ejerce contra el piloto (`BUYER_JOURNEY_AI_GATE=real`), y allí esta
 * prueba no sustituye a la aceptación del piloto.
 *
 * «COMPRAR ANTES DE», CALENDARIO Y BANDA DE PLAZO: la prueba ejerce la única vía que la interfaz
 * ofrece hoy y comprueba lo que enseña, sin darlo por bueno ni inventarlo. El cálculo existe desde
 * #1509 y #1510, pero la fecha necesaria en obra exige un enlace explícito compra→necesidad (fila
 * del cronograma → nodo WBS) que ninguna pantalla permite crear: el panel de enlaces canónicos es
 * de solo lectura y la consulta de fecha solo previsualiza («la actividad elegida no se guarda»).
 * El hueco está en #1620. Si algún día la interfaz deja enlazar, esta etapa exige la fecha y la
 * banda de verdad; mientras tanto comprueba el estado honesto y lo declara.
 *
 * El tenant es el sintético de E2E, con un solo humano: la autoaprobación de la WBS está relajada
 * por el sembrado del tenant (misma relajación declarada que usa la UAT integral). No es un estado
 * seguro y no se aplica a ningún tenant real.
 */
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page, type TestInfo } from "@playwright/test";

import { approveSyntheticReviewThroughUi } from "./support/nightly-synthetic-review";
import { openProjects, signInWithClerk } from "./support/p0b-auth";
import { Pj01RunRecorder } from "./support/pj01/run-recorder";
import { uploadDocumentThroughUi } from "./support/pj01/upload";

const FIXTURE_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "triplet");
const CONTRACT_FILE = path.join(FIXTURE_DIR, "triplet-contract.docx");
const BUDGET_FILE = path.join(FIXTURE_DIR, "triplet-budget.xlsx");
const SCHEDULE_FILE = path.join(FIXTURE_DIR, "triplet-schedule.xlsx");
const WBS_DRAFT_TITLE = "WBS del recorrido desde proyecto vacío";

const manifest = JSON.parse(readFileSync(path.join(FIXTURE_DIR, "triplet.manifest.json"), "utf8")) as {
  expected_rules: string[];
};

const AI_IS_MOCKED = process.env.C2PRO_AI_MOCK === "1";
const DOCUMENT_BUDGET_MS = 240_000;

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = `Recorrido vacío ${runTag}`;
const projectCode = `RV${runTag}`;
const PACKAGE_REFERENCE = "RV-P01";
const PACKAGE_NAME = "Estructura metálica de la nave";
const WBS_NODE_LABEL = "1.2 · Estructura metálica";

function pendingStage(testInfo: TestInfo, stage: string, reason: string): void {
  testInfo.annotations.push({ type: "pendiente", description: `${stage}: ${reason}` });
  console.log(`PENDIENTE M-5b ${stage}: ${reason}`);
}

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
    `${filename} debe llegar a ${state} sin recargar a mano`,
  ).toHaveText(state, { timeout: DOCUMENT_BUDGET_MS });
}

/** El asistente de creación, por los mismos campos que rellena una persona. */
async function createProjectThroughWizard(page: Page): Promise<string> {
  await openProjects(page);
  await page.goto("/projects/new");
  await expect(page).toHaveURL(/\/projects\?create=1/, { timeout: 30_000 });
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible();
  await wizard.getByTestId("project-name-input").fill(projectName);
  await wizard.getByTestId("project-code-input").fill(projectCode);
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Siguiente paso" }).click();
  await wizard.getByTestId("client-name-input").fill("Cliente sintético del recorrido");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Revisar proyecto" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(projectName);
  await wizard.getByRole("button", { name: "Crear proyecto", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 60_000 });
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})\//)?.[1];
  if (!projectId) throw new Error("M5B_PROJECT_ID_UNRESOLVED: la URL del proyecto recién creado no trae su identificador");
  return projectId;
}

/**
 * Sube un documento y, si el análisis lo deja pendiente de una persona, lo aprueba en la cola de
 * revisión. La aprobación es la del producto: la cola, el POST y el vínculo con la generación.
 */
async function uploadAndApprove(
  page: Page,
  recorder: Pj01RunRecorder,
  projectId: string,
  filePath: string,
  documentType: string,
): Promise<{ documentId: string; approved: boolean }> {
  const filename = path.basename(filePath);
  const upload = await uploadDocumentThroughUi(page, recorder, { projectId, filePath, documentType });
  await openSection(page, projectId, "documents");
  const row = documentRow(page, filename);
  await expect(row, `${filename} debe aparecer en el registro de documentos`).toBeVisible({ timeout: 30_000 });

  const cta = row.getByTestId("document-review-cta");
  await expect
    .poll(
      async () => {
        if ((await cta.count()) > 0) return "revisión";
        const badge = await row.getByTestId("document-status-badge").innerText().catch(() => "");
        return /analy[sz]ed|parsed|analiz|procesad/i.test(badge) ? "resuelto" : "esperando";
      },
      { message: `${filename}: el análisis debe resolver a revisión humana o a documento procesado`, timeout: 180_000 },
    )
    .not.toBe("esperando");

  if ((await cta.count()) === 0) {
    return { documentId: upload.documentId, approved: false };
  }
  if (!AI_IS_MOCKED) {
    // Con IA real la decisión es del comprador, no de la prueba: se deja constancia y se sigue.
    pendingStage(
      test.info(),
      `revisión humana de ${filename}`,
      "con IA real el hallazgo no es determinista: la aprobación humana se ejerce contra el piloto",
    );
    return { documentId: upload.documentId, approved: false };
  }
  const response = await approveSyntheticReviewThroughUi(page, {
    projectId,
    documentId: upload.documentId,
    expectedGeneration: 1,
    openReview: () => cta.first().click(),
  });
  const body = (await response.text().catch(() => "")).slice(0, 400);
  expect(response.status(), `la aprobación debe aceptarse: ${body}`).toBeLessThan(300);
  await openSection(page, projectId, "documents");
  await expectDocumentState(page, filename, /analy[sz]ed|analiz|procesad/i);
  return { documentId: upload.documentId, approved: true };
}

test.describe("M-5b recorrido del comprador desde proyecto vacío", () => {
  test("crea el proyecto, sube contrato, presupuesto y cronograma, aprueba, evalúa coherencia y llega al plan de compras", async ({
    page,
  }, testInfo) => {
    test.setTimeout(1_500_000);
    const recorder = Pj01RunRecorder.fromEnv();

    // ── 1. El comprador entra ────────────────────────────────────────────────────────────
    await test.step("entra con Clerk", async () => {
      await signInWithClerk(page);
    });

    // ── 2. Crea el proyecto ──────────────────────────────────────────────────────────────
    const projectId = await test.step("crea el proyecto en el asistente", async () => {
      const id = await createProjectThroughWizard(page);
      console.log(`M-5b proyecto=${projectName} código=${projectCode} id=${id}`);
      return id;
    });

    // ── 3 y 4. Contrato: subida y revisión humana ────────────────────────────────────────
    const contract = await test.step("sube el contrato y lo aprueba en revisión", async () => {
      const result = await uploadAndApprove(page, recorder, projectId, CONTRACT_FILE, "contract");
      console.log(
        `M-5b contrato document=${result.documentId} aprobado=${result.approved ? "sí" : "no"}`,
      );
      return result;
    });

    // ── 5. Presupuesto y cronograma ──────────────────────────────────────────────────────
    await test.step("sube el presupuesto y el cronograma sintéticos", async () => {
      for (const [filePath, documentType] of [
        [BUDGET_FILE, "budget"],
        [SCHEDULE_FILE, "schedule"],
      ] as const) {
        const upload = await uploadDocumentThroughUi(page, recorder, { projectId, filePath, documentType });
        console.log(`M-5b ${path.basename(filePath)} document=${upload.documentId}`);
      }
      await openSection(page, projectId, "documents");
      await expectDocumentState(page, path.basename(BUDGET_FILE), /analy[sz]ed|parsed|analiz|procesad/i);
      await expectDocumentState(page, path.basename(SCHEDULE_FILE), /analy[sz]ed|parsed|analiz|procesad/i);
    });

    // ── 6. Coherencia del triplete ───────────────────────────────────────────────────────
    await test.step("evalúa la coherencia del triplete", async () => {
      await openSection(page, projectId, "coherence");
      const evaluate = page.getByRole("button", { name: /^evaluar coherencia$/i });
      await expect(evaluate, "el triplete completo habilita la evaluación").toBeEnabled({ timeout: 60_000 });
      const answered = page.waitForResponse(
        (response) => response.request().method() === "POST" && /\/coherence\/evaluate/.test(response.url()),
        { timeout: 180_000 },
      );
      await evaluate.click();
      const response = await answered;
      expect(response.status(), "la evaluación de coherencia debe aceptarse").toBeLessThan(300);
      const evaluated = (await response.json()) as { alerts?: { rule_id?: string }[] };
      const rules = new Set((evaluated.alerts ?? []).map((alert) => alert.rule_id));
      for (const rule of manifest.expected_rules) {
        expect(rules, `${rule} debe salir del triplete`).toContain(rule);
      }
      console.log(`M-5b coherencia: ${[...rules].join(", ") || "sin reglas"}`);
    });

    // ── 7. WBS: cargar, enviar y aprobar ─────────────────────────────────────────────────
    await test.step("crea su WBS en el panel gobernado, la envía a aprobación y la aprueba", async () => {
      await openSection(page, projectId, "wbs");
      const panel = page.getByTestId("governed-wbs-change-sets-panel");
      await expect(panel, "el panel de cambios de la WBS debe cargar").toBeVisible({ timeout: 60_000 });
      await page.getByLabel("New change set title").fill(WBS_DRAFT_TITLE);
      await page.getByRole("button", { name: "Create draft" }).first().click();
      const tree = page.getByTestId("governed-wbs-candidate-tree");

      // Nodo raíz del proyecto.
      await page.getByLabel("Candidate node code").fill("1");
      await page.getByLabel("Candidate node name").fill("Obra del recorrido");
      await page.getByRole("button", { name: "Add candidate node" }).click();
      await expect(tree, "el nodo raíz tiene que estar en el borrador").toContainText("Obra del recorrido", {
        timeout: 60_000,
      });

      // Nodo de trabajo bajo el raíz: es el que el paquete podrá enlazar.
      await page.getByLabel("Candidate node code").fill("1.2");
      await page.getByLabel("Candidate node name").fill("Estructura metálica");
      await page.getByLabel("Candidate parent").selectOption({ index: 1 });
      await page.getByRole("button", { name: "Add candidate node" }).click();
      await expect(tree, "el nodo de trabajo tiene que estar en el borrador").toContainText(
        "Estructura metálica",
        { timeout: 60_000 },
      );

      await page.getByRole("button", { name: "Submit for review" }).click();
      await expect(
        page.getByTestId("governed-wbs-decision-panel"),
        "el borrador enviado abre la decisión de aprobación",
      ).toBeVisible({ timeout: 90_000 });
      await page.getByRole("button", { name: "Approve submitted change set" }).click();
      const authorityLabel = page.getByTestId("wbs-authority-label");
      await expect(
        authorityLabel,
        "tras aprobar, el proyecto tiene que enseñar su WBS aprobada",
      ).toContainText(/aprobad|approved/i, { timeout: 90_000 });
      // La etiqueta de autoridad de la WBS sigue en inglés («Approved WBS Baseline #1») aunque la
      // regla de producto es que toda la interfaz esté en español. Se anota, no se da por buena.
      if (/approved|baseline|draft/i.test(await authorityLabel.innerText())) {
        testInfo.annotations.push({
          type: "incidencia",
          description: `WBS_AUTHORITY_LABEL_EN_INGLES: la etiqueta de autoridad dice «${await authorityLabel.innerText()}»`,
        });
      }
      // El árbol llega plegado: sin desplegarlo, el nodo hijo no está en pantalla.
      const expandAll = page.getByTestId("wbs-expand-all-button");
      if ((await expandAll.count()) > 0) await expandAll.first().click();
      // El árbol llega plegado y el código del nodo lo decide el servidor: se comprueba el nombre,
      // que es lo que la persona lee en el árbol del proyecto.
      await expect(
        page.getByTestId("wbs-tree-view").getByText("Estructura metálica", { exact: false }).first(),
        "el nodo aprobado tiene que estar en el árbol del proyecto",
      ).toBeVisible({ timeout: 30_000 });
      console.log("M-5b WBS creada y aprobada");
    });

    // ── 8. Un paquete de compra enlazado a la WBS aprobada ───────────────────────────────
    await test.step("registra un paquete de compra enlazado a un nodo aprobado", async () => {
      await openSection(page, projectId, "procurement-plan");
      await expect(
        page.getByRole("heading", { name: "Paquetes" }),
        "el plan de compras debe abrirse en el proyecto recién creado",
      ).toBeVisible({ timeout: 30_000 });
      await page.getByRole("button", { name: "Nuevo paquete" }).click();
      const form = page
        .locator("form")
        .filter({ has: page.getByRole("heading", { name: "Nuevo paquete de compra" }) });
      await expect(form, "el alta de paquete debe estar disponible con la WBS aprobada").toBeVisible({
        timeout: 30_000,
      });
      await form.getByLabel("Referencia").fill(PACKAGE_REFERENCE);
      await form.getByLabel("Nombre del paquete").fill(PACKAGE_NAME);
      await form.locator('select[name="node"]').selectOption({ label: WBS_NODE_LABEL });
      await form.getByRole("button", { name: "Guardar paquete" }).click();
      await expect(page.getByText("Paquete registrado."), "el alta debe confirmarse").toBeVisible({
        timeout: 60_000,
      });
      await expect(
        page.locator(`article[aria-label="${PACKAGE_REFERENCE}: ${PACKAGE_NAME}"]`),
        "el paquete recién creado debe estar en el plan",
      ).toBeVisible({ timeout: 60_000 });
      console.log(`M-5b paquete=${PACKAGE_REFERENCE} nodo=${WBS_NODE_LABEL}`);
    });

    // ── 9. Lo que el plan deriva de verdad, y lo que todavía no ──────────────────────────
    await test.step("lee el plan con sus datos derivados y declara lo que falta", async () => {
      // Cobertura por nodo: sale de la WBS aprobada y del paquete, no de un sembrado. El estado se
      // pinta dentro de la fila del paquete, así que se lee la lista y se busca el estado en ella.
      const planList = page.getByRole("list", { name: "Paquetes de compra" });
      await expect(planList, "el plan debe listar los paquetes del proyecto").toBeVisible({ timeout: 30_000 });
      const planText = await planList.innerText();
      const coverageMatch = /(Cubierto|Parcial|En curso|Pendiente|Sin compras)/.exec(planText);
      if (coverageMatch) {
        testInfo.annotations.push({
          type: "cobertura",
          description: `estado de cobertura que enseña el plan: ${coverageMatch[1]}`,
        });
      } else {
        // El paquete y su nodo se leen, pero el estado de cobertura por nodo no aparece en el plan.
        // Se anota como incidencia con lo que sí se lee; no se da por bueno ni se inventa.
        testInfo.annotations.push({
          type: "incidencia",
          description: `COBERTURA_NO_VISIBLE: el plan no enseña estado de cobertura para el nodo con paquete. Lo que lee: ${planText.replace(/\s+/g, " ").slice(0, 300)}`,
        });
      }

      // Importes: las tres columnas son obligatorias. Sin presupuesto aprobado y sin importe
      // comprado, las tres celdas dicen «sin dato»; nunca un cero inventado.
      for (const header of ["Contratado", "Coste previsto", "Comprado"]) {
        await expect(
          page.getByRole("columnheader", { name: header }).first(),
          `el plan tiene que enseñar la columna «${header}»`,
        ).toBeVisible({ timeout: 30_000 });
      }
      const packageRow = page.getByRole("row").filter({ hasText: PACKAGE_REFERENCE }).first();
      await expect(packageRow, "sin datos de coste, el paquete dice «sin dato»").toContainText("sin dato");
      await expect(packageRow, "un importe que no existe nunca se pinta como cero").not.toContainText("0,00 EUR");

      // Calendario: con un paquete sin fecha en obra ni recorrido, lo honesto es decir por qué no
      // lo sitúa. Que lo sitúe sin esos datos sería el defecto.
      await expect(
        page.getByRole("heading", { name: "Calendario de compras" }),
        "el plan debe traer su calendario",
      ).toBeVisible({ timeout: 30_000 });
      const scheduled = page.getByRole("list", { name: /Compras previstas en \d+ días/ });
      const nothingToBuy = page.getByRole("status").filter({ hasText: /Nada que comprar/ });
      if ((await scheduled.count()) > 0) {
        await expect(scheduled.getByRole("listitem").first()).toBeVisible();
      } else {
        await expect(nothingToBuy, "el calendario debe decir por qué no sitúa el paquete").toBeVisible({
          timeout: 30_000,
        });
      }
      // «Comprar antes de» y la banda salen de la fecha necesaria en obra. Se ejerce la única vía
      // que la interfaz ofrece hoy —la consulta del plan— y se comprueba qué dice de sí misma y qué
      // enseña la fila del paquete. Si el producto llega a enlazar la actividad, esto exigirá fecha
      // y banda de verdad; hoy exige que no se finja ninguna de las dos.
      await test.step("consulta la fecha necesaria en obra y comprueba el estado real del paquete", async () => {
        // La fila del plan no es una tabla: cada paquete es un artículo con su nombre accesible, y
        // dentro vive la consulta de fecha. Se ancla ahí para no confundirla con la tabla de importes.
        const packageCard = page.locator(
          `article[aria-label="${PACKAGE_REFERENCE}: ${PACKAGE_NAME}"]`,
        );
        await expect(packageCard, "el paquete debe estar en el plan").toBeVisible({ timeout: 30_000 });
        // La consulta de fecha vive dentro del detalle del paquete, que arranca plegado: se abre
        // como lo abriría el comprador antes de buscarla.
        await packageCard.getByText(`Detalle de ${PACKAGE_REFERENCE}`, { exact: false }).click();
        const needDate = packageCard.getByRole("region", { name: "Fecha necesaria en obra" });
        await expect(
          needDate,
          "el plan tiene que ofrecer la consulta de fecha necesaria en obra",
        ).toBeVisible({ timeout: 30_000 });
        await needDate.getByRole("button", { name: "Consultar fecha necesaria en obra" }).click();
        await expect(
          needDate.getByText(/la actividad elegida no se guarda/i),
          "la consulta es una vista previa y debe decirlo",
        ).toBeVisible({ timeout: 30_000 });

        const buyBefore = packageCard
          .getByText(/Sin fecha confirmada|\d{2}\/\d{2}\/\d{4}/)
          .first();
        await expect(buyBefore, "«comprar antes de» debe decir una fecha o decir que no la tiene").toBeVisible({
          timeout: 30_000,
        });
        const buyBeforeText = (await buyBefore.innerText()).trim();

        const band = packageCard
          .getByText(/^(Justo|Tarde|Holgado|Sin evaluar|No aplica)$/)
          .first();
        await expect(band, "la banda de plazo debe estar o decir que no se ha evaluado").toBeVisible({
          timeout: 30_000,
        });
        const bandText = (await band.innerText()).trim();

        if (/Sin fecha confirmada/i.test(buyBeforeText)) {
          // Estado honesto de hoy: no hay fecha, no hay banda, y la interfaz dice por qué. El motivo
          // no es del proyecto vacío sino del producto: no hay pantalla que cree el enlace.
          await expect(
            band,
            "sin fecha necesaria en obra la banda no puede estar evaluada",
          ).toHaveText(/Sin evaluar/);
          testInfo.annotations.push({
            type: "incidencia",
            description:
              "COMPRA_SIN_FECHA (P0 #1620): el paquete no tiene «comprar antes de» ni banda porque " +
              "ninguna pantalla permite enlazar el paquete con una actividad del cronograma; el panel " +
              "de enlaces canónicos es de solo lectura y la consulta de fecha no guarda la actividad",
          });
        } else {
          // Con fecha, la banda no puede quedarse sin evaluar: es lo que el comentario de cabecera
          // promete exigir en cuanto la interfaz permita enlazar la actividad.
          expect(bandText, "con «comprar antes de» hay banda de plazo, no «Sin evaluar»").not.toBe(
            "Sin evaluar",
          );
          testInfo.annotations.push({
            type: "compra",
            description: `«comprar antes de» con fecha (${buyBeforeText}) y banda «${bandText}»`,
          });
        }
        console.log(`M-5b comprar-antes-de=${buyBeforeText} banda=${bandText}`);
      });

      // La alerta contractual y la salud del proyecto no forman parte de este criterio; se deja
      // constancia de que no se han ejercido aquí para que nadie las lea como verificadas.
      testInfo.annotations.push({
        type: "alcance",
        description: `contrato aprobado=${contract.approved ? "sí" : "no"}; alertas C4 y Salud no se ejercen en este recorrido`,
      });
    });
  });
});
