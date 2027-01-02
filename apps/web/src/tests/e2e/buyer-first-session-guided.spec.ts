/**
 * JAN-FS-03 — La primera sesión guiada, recorrida SOLO con los botones de la guía.
 *
 * El criterio de enero dice «sin ayuda». M-5b (`buyer-journey-empty-project.spec.ts`) demuestra que
 * el producto lleva de un proyecto vacío al plan de compras, pero lo hace navegando por URL: quien
 * escribe las rutas ya sabe dónde está cada cosa. Esta prueba hace el camino contrario: crea el
 * proyecto en el asistente y, desde ahí, no vuelve a escribir una URL; solo pulsa lo que la guía le
 * ofrece, y comprueba dos cosas que una guía puede estropear sin que nadie lo note:
 *
 *   1. que el botón de cada paso lleva de verdad a la sección que promete;
 *   2. que la guía no da por hecho nada que no lo esté: con el proyecto recién creado, el paso del
 *      contrato está «ahora» y el resto «después», nunca «hecho».
 *
 * QUÉ NO PRUEBA: las subidas (las cubre M-5b, con sus ficheros sintéticos) ni el avance de estado
 * hasta «Primera sesión completada», que exige documentos analizados y WBS aprobada. Esta prueba se
 * queda en la puerta de entrada, que es donde el comprador se pierde.
 *
 * Sin `page.route` ni estado precargado: el proyecto lo crea la prueba por la interfaz.
 */
import { expect, test, type Page } from "@playwright/test";

import { signInWithClerk } from "./support/p0b-auth";

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = `Primera sesión ${runTag}`;
const projectCode = `PS${runTag}`;

/** El asistente de creación, por los mismos campos que rellena una persona. */
async function createProjectThroughWizard(page: Page): Promise<string> {
  await page.goto("/projects?create=1");
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible();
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

test.describe("JAN-FS-03 primera sesión guiada del comprador", () => {
  test("el comprador nuevo avanza por la guía sin escribir una URL", async ({ page }) => {
    test.setTimeout(600_000);

    await test.step("entra con Clerk", async () => {
      await signInWithClerk(page);
    });

    const projectId = await test.step("crea el proyecto en el asistente", async () => {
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
    });

    await test.step("el botón del contrato abre la subida del contrato, no una página cualquiera", async () => {
      await page.getByTestId("first-session-action-contract").click();
      await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/documents`), { timeout: 30_000 });
      await expect(page.getByTestId("documents-upload-dialog-shell")).toBeVisible({ timeout: 30_000 });
      // Abrir la subida no es subir: el paso sigue pendiente.
      await expect(page.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
    });

    await test.step("en móvil la guía se sigue pudiendo pulsar", async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("documents-upload-dialog-shell")).toBeHidden({ timeout: 30_000 });
      const action = page.getByTestId("first-session-action-contract");
      await expect(action).toBeVisible({ timeout: 30_000 });
      const box = await action.boundingBox();
      expect(box?.height ?? 0, "el botón del paso tiene que medir al menos 44 px").toBeGreaterThanOrEqual(44);
    });
  });
});
