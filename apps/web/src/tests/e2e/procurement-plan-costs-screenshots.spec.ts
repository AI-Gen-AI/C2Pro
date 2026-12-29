import { test, expect } from "@playwright/test";

import { establishAuthenticatedSession, openProjects } from "./support/p0b-auth";

/**
 * Capturas de la pantalla de importes del plan de compras, para revisión visual.
 *
 * Solo datos sintéticos del andamiaje de CI: no se captura identidad, ni correo,
 * ni ningún dato de proveedor. La prueba no modifica nada: abre el primer
 * proyecto del listado y su pestaña de plan de compras, y guarda la pantalla.
 *
 * Si el sembrado no trae paquetes, la pantalla se captura igualmente en su
 * estado vacío: la captura sirve para revisar el dibujo, no para acreditar datos.
 */
test.describe("capturas del plan de compras", () => {
  test.describe.configure({ timeout: 120_000 });

  test.beforeEach(async ({ page }) => {
    // El proyecto `chromium` puede traer ya una sesion iniciada en el estado
    // guardado: en ese caso Clerk rechaza un segundo inicio ("You're already
    // signed in"). Se comprueba primero si la shell de proyectos ya responde y
    // solo se inicia sesion cuando hace falta.
    await page.goto("/projects");
    const shell = page.locator('#main-content h1:has-text("Proyectos")');
    const alreadyIn = await shell
      .waitFor({ state: "visible", timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!alreadyIn) await establishAuthenticatedSession(page);
  });

  test("captura la pantalla de importes del primer proyecto", async ({ page }) => {
    await openProjects(page);

    const firstProject = page.locator('a[href^="/projects/"]').first();
    await expect(firstProject).toBeVisible({ timeout: 60_000 });
    await firstProject.click();
    await page.waitForURL(/\/projects\/[0-9a-f-]{36}/, { timeout: 60_000 });

    const projectId = /\/projects\/([0-9a-f-]{36})/.exec(page.url())?.[1];
    expect(projectId, "el proyecto abierto tiene identificador").toBeTruthy();

    await page.goto(`/projects/${projectId}/procurement-plan`);
    await expect(page.getByRole("heading").first()).toBeVisible({ timeout: 60_000 });

    // La pantalla completa, tal cual la ve una persona.
    await page.screenshot({
      path: test.info().outputPath("importes-plan-compras.png"),
      fullPage: true,
    });

    // Y el detalle de la tabla de importes, si hay paquetes sembrados.
    const costs = page.getByTestId("procurement-package-costs");
    if (await costs.count()) {
      await costs.first().screenshot({ path: test.info().outputPath("importes-tabla-costes.png") });
    }
  });
});
