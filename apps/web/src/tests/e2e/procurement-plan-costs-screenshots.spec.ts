import { test, expect } from "@playwright/test";

import { establishAuthenticatedSession, openProjects } from "./support/p0b-auth";

/**
 * Capturas de la pantalla de importes del plan de compras, para revisión visual.
 *
 * El proyecto que se captura lo deja sembrado el carril E2E
 * (`apps/api/tests/e2e_seed/seed_procurement_plan_costs.py`): WBS aprobada, tres paquetes y su
 * importe comprado, todo sintético. Aquí solo se abre y se captura; el spec no siembra nada.
 *
 * La aprobación de esa WBS está **sembrada, no ejercitada en CI**: el producto exige que quien
 * aprueba sea distinto de quien envía (`WBS_GOVERNANCE_FORBIDDEN`, separación de funciones) y el
 * carril tiene una sola identidad. Por eso el fixture carga la baseline fuera de banda, como ya
 * hace el soporte de pruebas del repositorio.
 *
 * Lo que la captura sí acredita: el plan de compras con tres paquetes reales del producto, sus
 * referencias y sus nodos de la WBS aprobada.
 *
 * Lo que NO acredita, y por qué: la pantalla de importes (`ProcurementCostsPanel`) existe como
 * componente pero **no está montada en ninguna página** de esta base, así que la tabla de
 * importes solo se captura si aparece; no se inventa. Y aunque estuviera montada, «Partida
 * contratada» y el calendario seguirían en «sin dato», porque piden una línea de coste aprobada
 * del presupuesto y una fecha de necesidad verificada contra una actividad aprobada.
 */
const SEEDED_PROJECT_ID = "00000000-0000-0000-0000-00000000c311";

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
    await openProjects(page);
  });

  test("captura el plan de compras del proyecto sembrado", async ({ page }) => {
    await page.goto(`/projects/${SEEDED_PROJECT_ID}/procurement-plan`);
    // El nombre «Plan de compras» aparece mas de una vez en la pantalla: se pide el titulo
    // por su identificador, que es unico.
    await expect(page.locator("#procurement-title")).toBeVisible({ timeout: 60_000 });

    // Los tres paquetes del fixture: si el sembrado no llego, esto falla en vez de dejar
    // una captura vacia por buena.
    const packageList = page.getByRole("list", { name: "Paquetes de compra" });
    await expect(packageList).toBeVisible({ timeout: 60_000 });
    for (const reference of ["PC-001", "PC-002", "PC-003"]) {
      await expect(packageList).toContainText(reference);
    }
    await expect(packageList).toContainText("1.1"); // el nodo de la WBS sembrada

    await page.screenshot({
      path: test.info().outputPath("importes-plan-compras.png"),
      fullPage: true,
    });

    // La tabla de importes solo existe cuando la pantalla de importes esta montada en una
    // pagina del producto. Hoy no lo esta en esta base, asi que la captura es condicional:
    // si aparece, se guarda; si no, no se inventa.
    const costs = page.getByRole("table", { name: "Importes de los paquetes de compra" });
    if (await costs.count()) {
      await costs.first().screenshot({ path: test.info().outputPath("importes-tabla-costes.png") });
    }
  });
});
