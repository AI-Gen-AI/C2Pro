import { test, expect, type Page } from "@playwright/test";

import { establishAuthenticatedSession, openProjects } from "./support/p0b-auth";

/**
 * Capturas de la pantalla de importes del plan de compras, para revisión visual.
 *
 * Solo datos sintéticos: el spec crea su propio proyecto, aprueba una WBS mínima por la
 * API gobernada (cambio → nodos → enviar → aprobar) y registra tres paquetes de compra con
 * su importe comprado. Nada de identidad, correo ni proveedor real.
 *
 * Por qué por la API y no por la interfaz: la pantalla de importes solo tiene algo que
 * enseñar cuando hay una WBS aprobada y paquetes con importe. Eso son seis pasos de
 * gobierno que aquí se piden a la API real del producto (la misma que usa la interfaz),
 * en vez de sembrar filas por detrás y fabricar un estado aprobado que nadie aprobó.
 *
 * Lo que esta captura NO acredita: la partida contratada (necesita una línea de coste
 * aprobada en el presupuesto) y el calendario de compras (necesita fecha de necesidad
 * verificada contra una actividad aprobada). Sin esas cadenas, la pantalla las deja en
 * «sin dato», y así se ve en la captura.
 */
type ApiResult = { status: number; data: unknown };

const PROJECT_CURRENCY = "EUR";

async function api(
  page: Page,
  url: string,
  method: "GET" | "POST" | "PUT" = "GET",
  body?: Record<string, unknown>,
): Promise<ApiResult> {
  return page.evaluate(
    async ({ target, verb, payload }) => {
      // Solo la página con la sesión activa lee su token; nunca sale de aquí.
      const token = await window.Clerk?.session?.getToken();
      if (!token) throw new Error("PLAN_COMPRAS_SIN_TOKEN_DE_SESION");
      const response = await fetch(target, {
        method: verb,
        headers: {
          Authorization: `Bearer ${token}`,
          ...(payload ? { "Content-Type": "application/json" } : {}),
        },
        ...(payload ? { body: JSON.stringify(payload) } : {}),
      });
      const data: unknown = await response.json().catch(() => null);
      return { status: response.status, data };
    },
    { target: url, verb: method, payload: body },
  );
}

/** Un paso del sembrado: si la API no acepta, el fallo dice cuál y con qué respuesta. */
async function step(
  label: string,
  call: Promise<ApiResult>,
): Promise<Record<string, any>> {
  const result = await call;
  if (result.status >= 300) {
    throw new Error(`${label} -> HTTP ${result.status}: ${JSON.stringify(result.data)}`);
  }
  return (result.data ?? {}) as Record<string, any>;
}

test.describe("capturas del plan de compras", () => {
  test.describe.configure({ timeout: 180_000 });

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

  test("captura la pantalla de importes con paquetes sinteticos", async ({ page }) => {
    const stamp = Date.now();

    // 1. Un proyecto propio, para no tocar el del resto de la suite.
    const project = await step(
      "crear proyecto",
      api(page, "/api/v1/projects", "POST", {
        name: `Plan de compras E2E ${stamp}`,
        description: "Datos sinteticos para la captura del plan de compras (CI).",
        currency: PROJECT_CURRENCY,
      }),
    );
    const projectId = String(project.id);
    expect(projectId, "el proyecto creado tiene identificador").toMatch(/^[0-9a-f-]{36}$/);

    // 2. WBS aprobada por el camino gobernado: un cambio, sus nodos, enviar y aprobar.
    const changeSet = await step(
      "abrir el cambio de WBS",
      api(page, `/api/v1/projects/${projectId}/wbs-governance/change-sets`, "POST", {
        title: "WBS sintetica del plan de compras",
      }),
    );
    const changeSetId = String(changeSet.id);
    let revision = Number(changeSet.revision);

    const addNode = async (name: string, code: string, parentId: string | null): Promise<string> => {
      const response = await step(
        `anadir el nodo ${code}`,
        api(page, `/api/v1/projects/${projectId}/wbs-governance/change-sets/${changeSetId}/commands`, "POST", {
          expected_revision: revision,
          command: { type: "ADD_NODE", node: { name, code }, parent_id: parentId },
        }),
      );
      revision = Number(response.revision);
      const ids = (response.node_ids ?? []) as string[];
      expect(ids.length, `el nodo ${code} tiene identificador`).toBeGreaterThan(0);
      return String(ids[0]);
    };

    const rootId = await addNode("Estructura e instalaciones", "1", null);
    const electricalId = await addNode("Instalacion electrica", "1.1", rootId);
    const coolingId = await addNode("Climatizacion", "1.2", rootId);

    const submitted = await step(
      "enviar el cambio de WBS",
      api(page, `/api/v1/projects/${projectId}/wbs-governance/change-sets/${changeSetId}/submit`, "POST", {
        expected_revision: revision,
      }),
    );
    const approved = await step(
      "aprobar el cambio de WBS",
      api(page, `/api/v1/projects/${projectId}/wbs-governance/change-sets/${changeSetId}/approve`, "POST", {
        expected_revision: Number(submitted.submitted_revision),
        expected_digest: String(submitted.submitted_digest),
      }),
    );
    expect(approved.status, "la WBS queda aplicada").toBe("APPLIED");

    // 3. Tres paquetes con su importe comprado, en moneda del proyecto.
    const packages = [
      { reference: "PC-001", name: "Cuadro general de baja tension", node: electricalId, amount: "84500.00" },
      { reference: "PC-002", name: "Cableado y bandejas", node: electricalId, amount: "31250.50" },
      { reference: "PC-003", name: "Enfriadora y conductos", node: coolingId, amount: "127900.00" },
    ];
    for (const item of packages) {
      const created = await step(
        `crear el paquete ${item.reference}`,
        api(page, `/api/v1/projects/${projectId}/procurement-plan/packages`, "POST", {
          reference: item.reference,
          name: item.name,
          wbs_node_id: item.node,
        }),
      );
      await step(
        `fijar el importe de ${item.reference}`,
        api(
          page,
          `/api/v1/projects/${projectId}/procurement-plan/packages/${String(created.id)}/amount`,
          "PUT",
          { amount: item.amount, currency: PROJECT_CURRENCY },
        ),
      );
    }

    // 4. La pantalla, con datos: paquetes, importes por paquete y acumulados por nodo.
    await page.goto(`/projects/${projectId}/procurement-plan`);
    await expect(page.getByRole("heading", { name: "Plan de compras" })).toBeVisible({ timeout: 60_000 });

    const packageTable = page.getByRole("table", { name: "Importes de los paquetes de compra" });
    await expect(packageTable).toBeVisible({ timeout: 60_000 });
    await expect(packageTable).toContainText("PC-001");
    await expect(packageTable).toContainText("PC-003");

    // El importe comprado de PC-001 no puede quedarse en «sin dato».
    const firstRow = packageTable.getByRole("row", { name: /PC-001/ });
    await expect(firstRow).toBeVisible();
    await expect(firstRow.locator("td").nth(2)).not.toHaveText(/sin dato/i);

    await expect(page.getByRole("table", { name: /Importes acumulados por nodo/ })).toBeVisible();

    await page.screenshot({
      path: test.info().outputPath("importes-plan-compras.png"),
      fullPage: true,
    });
    await packageTable.screenshot({ path: test.info().outputPath("importes-tabla-costes.png") });

    // 5. Y lo que el servidor dice de su propio plan, como evidencia junto a la imagen.
    const plan = await step(
      "leer el plan de compras",
      api(page, `/api/v1/projects/${projectId}/procurement-plan`),
    );
    const saved = (plan.packages ?? []) as Array<Record<string, unknown>>;
    expect(saved.length, "el plan guarda los tres paquetes").toBe(packages.length);
    const costs = (plan.package_costs ?? []) as Array<Record<string, unknown>>;
    expect(costs.length, "el plan devuelve el importe de los tres paquetes").toBe(packages.length);
    for (const item of costs) {
      expect(item.currency, "cada paquete lleva su moneda").toBe(PROJECT_CURRENCY);
      expect(item.purchased, "cada paquete lleva su importe comprado").not.toBeNull();
    }
  });
});
