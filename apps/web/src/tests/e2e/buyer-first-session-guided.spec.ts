/**
 * JAN-FS-03 — La primera sesión guiada, tal y como la hace un comprador nuevo.
 *
 * El criterio de enero dice «sin ayuda». M-5b (`buyer-journey-empty-project.spec.ts`) demuestra que
 * el producto lleva de un proyecto vacío al plan de compras, pero navega por URL: quien escribe las
 * rutas ya sabe dónde está cada cosa. Esta prueba hace el camino de una persona que acaba de entrar
 * y no sabe nada:
 *
 *   1. firma con Clerk y aterriza en el panel, con el inquilino SIN proyectos;
 *   2. pulsa «Crear mi proyecto» en la bienvenida (no escribe ninguna URL hasta aquí);
 *   3. crea el proyecto en el asistente;
 *   4. sigue con los botones de la guía, sin volver a escribir una ruta.
 *
 * Comprueba las dos cosas que se rompen sin que nadie lo note: que la bienvenida ofrece el camino
 * propio y no solo el proyecto de ejemplo, y que la guía no da por hecho nada que no lo esté (con
 * el proyecto recién creado, el contrato está «ahora» y los otros cinco «después»). También deja las
 * capturas de la aplicación con sesión iniciada en escritorio y móvil, que sube el carril.
 *
 * REQUISITO DE ENTORNO: el inquilino de la prueba tiene que estar sin proyectos cuando esta prueba
 * arranca (la bienvenida solo sale con cero proyectos). Por eso corre sola, en su propio proyecto de
 * Playwright y en su propio carril, antes de cualquier sembrado que cree un proyecto.
 *
 * QUÉ NO PRUEBA: las subidas (las cubre M-5b, con sus ficheros sintéticos) ni el avance de estado
 * hasta «Primera sesión completada», que exige documentos analizados y WBS aprobada. Esta prueba se
 * queda en la puerta de entrada, que es donde el comprador se pierde.
 *
 * Sin `page.route` ni estado precargado: el proyecto lo crea la prueba por la interfaz.
 */
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { signInWithClerk } from "./support/p0b-auth";

// Fuera de "test-results" a propósito: Playwright vacía ese directorio al empezar cada ejecución y
// el carril lanza tres seguidas (esta, M-5 y M-5b). Las capturas tienen que sobrevivir a las otras dos.
const CAPTURES_DIR = path.join("capturas", "primera-sesion");

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = `Primera sesión ${runTag}`;
const projectCode = `PS${runTag}`;

/** El asistente de creación, por los mismos campos que rellena una persona. */
async function createProjectThroughWizard(page: Page): Promise<string> {
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible({ timeout: 30_000 });
  await wizard.getByTestId("project-name-input").fill(projectName);
  await wizard.getByTestId("project-code-input").fill(projectCode);
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Siguiente paso" }).click();
  await wizard.getByTestId("client-name-input").fill("Cliente sintético de la primera sesión");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Revisar proyecto" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(projectName);
  await wizard.getByRole("button", { name: "Crear proyecto", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 60_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})\//)?.[1];
  if (!projectId) throw new Error("JANFS03_PROJECT_ID_UNRESOLVED: la URL del proyecto recién creado no trae su identificador");
  return projectId;
}

/**
 * Una captura en móvil de verdad: contexto nuevo con la misma sesión y el viewport pequeño DESDE
 * el principio. Redimensionar la página abierta no vale: el menú lateral se queda como estaba en
 * escritorio y la captura sale con el menú encima del contenido, que no es lo que ve un móvil.
 */
async function screenshotMobile(page: Page, file: string, ready?: string): Promise<void> {
  const browser = page.context().browser();
  if (!browser) throw new Error("JANFS03_NO_BROWSER: el contexto de la prueba no tiene navegador");
  const storageState = await page.context().storageState();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, storageState });
  try {
    const mobile = await context.newPage();
    await mobile.goto(page.url());
    await expect(mobile.locator("#main-content")).toBeVisible({ timeout: 60_000 });
    // La captura se toma con la pantalla ya cargada: a medio cargar, la cabecera del proyecto
    // enseña su identificador interno en vez del nombre y la foto miente sobre lo que ve el comprador.
    if (ready) await expect(mobile.getByTestId(ready)).toBeVisible({ timeout: 60_000 });
    await mobile.screenshot({ path: file, fullPage: true });
  } finally {
    await context.close();
  }
}

test.describe("JAN-FS-03 primera sesión guiada del comprador", () => {
  test("el comprador nuevo crea su proyecto y avanza por la guía", async ({ page }) => {
    test.setTimeout(900_000);

    await test.step("entra con Clerk", async () => {
      await signInWithClerk(page);
    });

    await test.step("el panel le ofrece crear su proyecto, y se lee en escritorio y en móvil", async () => {
      await page.goto("/dashboard");
      const create = page.getByTestId("first-session-create-project");
      await expect(
        create,
        "sin proyectos, la bienvenida tiene que ofrecer el proyecto del comprador, no solo el de ejemplo",
      ).toBeVisible({ timeout: 60_000 });
      await expect(page.getByTestId("first-session-sample-project")).toBeVisible();

      await page.setViewportSize({ width: 1440, height: 900 });
      await page.screenshot({ path: path.join(CAPTURES_DIR, "alta-escritorio.png"), fullPage: true });
      await screenshotMobile(page, path.join(CAPTURES_DIR, "alta-movil.png"));
    });

    const projectId = await test.step("crea el proyecto desde ese botón", async () => {
      await page.getByTestId("first-session-create-project").click();
      await expect(page, "el botón tiene que abrir el asistente de creación").toHaveURL(/\/projects\?create=1/, {
        timeout: 30_000,
      });
      const id = await createProjectThroughWizard(page);
      console.log(`JAN-FS-03 proyecto=${projectName} código=${projectCode} id=${id}`);
      return id;
    });

    await test.step("la guía aparece y no da por hecho ningún paso", async () => {
      await expect(page.getByTestId("buyer-first-session")).toBeVisible({ timeout: 30_000 });
      await expect(page.getByTestId("first-session-progress")).toHaveText("Paso 1 de 6");
      await expect(page.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
      for (const key of ["schedule", "budget", "review", "wbs", "procurement"]) {
        await expect(page.getByTestId(`first-session-step-${key}`)).toHaveAttribute("data-state", "later");
      }
      // Llegar a Documentos no es tener la subida abierta: el asistente deja aquí al comprador.
      await expect(
        page.getByTestId("documents-upload-dialog-shell"),
        "el diálogo de subida no puede estar abierto antes de pulsar el paso",
      ).toBeHidden();
    });

    await test.step("el botón del contrato abre la subida del contrato, no otra página", async () => {
      await page.getByTestId("first-session-action-contract").click();
      await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/documents`), { timeout: 30_000 });
      await expect(page.getByTestId("documents-upload-dialog-shell")).toBeVisible({ timeout: 30_000 });
      // Abrir la subida no es subir: el paso sigue pendiente.
      await expect(page.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
    });

    await test.step("en móvil la guía se sigue pudiendo pulsar", async () => {
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("documents-upload-dialog-shell")).toBeHidden({ timeout: 30_000 });
      await screenshotMobile(page, path.join(CAPTURES_DIR, "guia-movil.png"), "buyer-first-session");
      await page.setViewportSize({ width: 390, height: 844 });
      const action = page.getByTestId("first-session-action-contract");
      await expect(action).toBeVisible({ timeout: 30_000 });
      const box = await action.boundingBox();
      expect(box?.height ?? 0, "el botón del paso tiene que medir al menos 44 px").toBeGreaterThanOrEqual(44);
    });
  });
});
