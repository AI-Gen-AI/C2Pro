/** Test Suite ID: TS-WEB-JV1-T4-HEALTH */
import { expect, test, type Page } from "@playwright/test";

const fixturePage = "/src/tests/browser/jv1-health-b10/index.html";
const healthUrl = /\/api\/v1\/projects\/proyecto-sintetico\/health$/;
const screenshotDir = process.env.T4_SCREENSHOT_DIR;

async function openHealth(page: Page, search = "") {
  const responsePromise = page.waitForResponse(healthUrl);
  await page.goto(fixturePage + search);
  const response = await responsePromise;
  expect(response.fromServiceWorker()).toBe(true);
  expect(response.ok()).toBe(true);
  return page.getByRole("region", { name: "Dimensiones de salud" });
}

test("Salud: ejemplo mixto de T3, topes explicados y riesgos conservados", async ({
  page,
}) => {
  const dimensions = await openHealth(page);
  await expect(dimensions.getByRole("heading", { level: 3 })).toHaveText([
    "Plazo",
    "Coste",
    "Entregables",
    "Contrato",
  ]);
  const schedule = dimensions.getByRole("article", { name: "Plazo" });
  await expect(schedule.getByText("70", { exact: true })).toBeVisible();
  await expect(schedule.getByText("Vigilancia", { exact: true })).toBeVisible();
  await expect(
    dimensions
      .getByRole("article", { name: "Coste" })
      .getByText("40", { exact: true }),
  ).toBeVisible();
  const deliverables = dimensions.getByRole("article", { name: "Entregables" });
  await expect(deliverables.getByText("Sin datos")).toBeVisible();
  await expect(deliverables.getByText("Sin puntuación")).toBeVisible();
  await expect(deliverables.getByText("/ 100")).toHaveCount(0);
  await expect(
    deliverables.getByText(/registro de aceptación de entregables/),
  ).toBeVisible();
  await expect(
    deliverables.getByText(/Aún no hay un lugar en C2Pro/),
  ).toBeVisible();
  await expect(deliverables.getByRole("link")).toHaveCount(0);
  const risk = page.getByRole("region", { name: "Cobertura de riesgos" });
  await expect(
    risk.getByText("Calculado con 2 de 3 riesgos verificados"),
  ).toBeVisible();
  await risk.getByText("Pendientes de verificar").click();
  await expect(
    risk.getByText("Renovación de la garantía de obra"),
  ).toBeVisible();
  await expect(
    page
      .getByRole("region", { name: "Salud del documento" })
      .getByText("Evidencia encontrada"),
  ).toBeVisible();
  if (screenshotDir)
    await page.screenshot({
      path: `${screenshotDir}/t4-salud-general.png`,
      fullPage: true,
    });

  const contract = dimensions.getByRole("article", { name: "Contrato" });
  const disclosure = contract.getByText("¿Por qué esta puntuación?");
  await expect(contract.getByText("7 de 10")).not.toBeVisible();
  await disclosure.focus();
  await disclosure.press("Enter");
  await expect(contract.getByText("7 de 10")).toBeVisible();
  await expect(contract.getByText("Anexo: EPC-05")).toBeVisible();
  await expect(
    contract.getByText("Tope por una condición crítica incumplida"),
  ).toBeVisible();
  await expect(contract.getByText("39 puntos")).toBeVisible();
  if (screenshotDir)
    await contract.screenshot({
      path: `${screenshotDir}/t4-salud-explicacion.png`,
    });
  await disclosure.press("Space");
  await expect(contract.getByText("7 de 10")).not.toBeVisible();
});

test("Salud en móvil: un cronograma ausente enlaza a Documentos sin mostrar un cero", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 820 });
  const dimensions = await openHealth(page, "?sin-cronograma=1");
  const schedule = dimensions.getByRole("article", { name: "Plazo" });
  await expect(schedule.getByText("Sin datos")).toBeVisible();
  await expect(schedule.getByText("/ 100")).toHaveCount(0);
  await expect(schedule.getByText(/No hay un cronograma/)).toBeVisible();
  await expect(
    schedule.getByRole("link", { name: "Ir a Documentos" }),
  ).toHaveAttribute("href", "/projects/proyecto-sintetico/documents");
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(390);
  if (screenshotDir) {
    await schedule.getByText("¿Por qué esta puntuación?").click();
    await schedule.screenshot({
      path: `${screenshotDir}/t4-salud-sin-datos.png`,
    });
  }
});

test("Salud: Coste parcial explica las exclusiones sin nota ni sobrecoste", async ({
  page,
}) => {
  const dimensions = await openHealth(page, "?coste-parcial=1");
  const cost = dimensions.getByRole("article", { name: "Coste" });
  await expect(cost.getByText("Sin datos")).toBeVisible();
  await expect(cost.getByText(/La comparación es parcial/)).toBeVisible();
  await expect(cost.getByText("/ 100")).toHaveCount(0);
  await cost.getByText("¿Por qué esta puntuación?").click();
  await expect(
    cost.getByText(/Hoja · Precios auxiliares.*No se encontró la columna/),
  ).toBeVisible();
  await expect(
    cost.getByText(
      /Partida 1\.2 · Presupuesto.*Falta el importe de la partida/,
    ),
  ).toBeVisible();
  await expect(cost.getByText("Sobrecoste previsto")).toHaveCount(0);
  await expect(
    cost.getByText("Importe de previsión observado (sin comparar)"),
  ).toHaveCount(0);
  await expect(cost.getByText("Origen de la previsión")).toBeVisible();
  await expect(cost.getByText("Parcial", { exact: true })).toBeVisible();
});

test("Salud: compatibilidad con API v0 y aislamiento de un B10 ilegible", async ({
  page,
}) => {
  const risk = page.getByRole("region", { name: "Cobertura de riesgos" });
  await openHealth(page, "?sin-b10=1");
  await expect(
    risk.getByText("Calculado con 2 de 3 riesgos verificados"),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Dimensiones de salud" }),
  ).toHaveCount(0);
  await expect(
    page.getByText("No se pudieron mostrar las dimensiones de salud.", {
      exact: false,
    }),
  ).toHaveCount(0);

  await openHealth(page, "?b10-no-valido=1");
  await expect(page.getByRole("alert")).toHaveText(
    /No se pudieron mostrar las dimensiones de salud/,
  );
  await expect(
    risk.getByText("Calculado con 2 de 3 riesgos verificados"),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Dimensiones de salud" }),
  ).toHaveCount(0);
});

test("Salud: si falta el total de previsión dice No comparable, aunque haya exclusiones", async ({
  page,
}) => {
  const dimensions = await openHealth(page, "?coste-sin-total=1");
  const cost = dimensions.getByRole("article", { name: "Coste" });
  await expect(
    cost.getByText(/No comparable: falta el total de la previsión/),
  ).toBeVisible();
  await expect(cost.getByText("/ 100")).toHaveCount(0);
  await cost.getByText("¿Por qué esta puntuación?").click();
  await expect(cost.getByText("No comparable", { exact: true })).toBeVisible();
  await expect(cost.getByText(/Falta el importe de la partida/)).toBeVisible();
  await expect(cost.getByText("Sobrecoste previsto")).toHaveCount(0);
});

test("Salud: los hitos relativos no impiden la puntuación y se explican como excluidos", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 1024 });
  const dimensions = await openHealth(page, "?plazo-parcial=1");
  const schedule = dimensions.getByRole("article", { name: "Plazo" });
  await expect(schedule.getByText("70", { exact: true })).toBeVisible();
  await expect(
    schedule.getByText("Cobertura parcial", { exact: true }),
  ).toBeVisible();
  await schedule.getByText("¿Por qué esta puntuación?").click();
  await expect(
    schedule.getByText("Plazo sin fecha fija: depende de un hito"),
  ).toBeVisible();
  await expect(
    schedule.getByText("Hito de estructura: excluido del cálculo"),
  ).toBeVisible();
  await expect(schedule.getByText("Cláusula 3.2 · p. 1")).toBeVisible();
  await expect(
    schedule.getByText("10/04/2027 · Cláusula 3.1 · p. 3"),
  ).toBeVisible();
  await expect(
    schedule.getByText("19/04/2027 · Actividad: FIN-01"),
  ).toBeVisible();
  await expect(
    dimensions.getByText(
      "Detalle por dimensión. La salud global todavía no incluye estas puntuaciones.",
    ),
  ).toBeVisible();
  await expect(
    schedule.getByText(/Hito 2|Ver ID completo|Ver identificadores/),
  ).toHaveCount(0);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(390);
  if (screenshotDir) {
    const box = await schedule.boundingBox();
    if (!box) throw new Error("Schedule card is not visible");
    await page.screenshot({
      path: `${screenshotDir}/t4-plazo-parcial-movil.png`,
      clip: {
        x: 0,
        y: 0,
        width: 390,
        height: Math.ceil(box.y + box.height + 10),
      },
    });
  }
});

test("Salud: no revela UUID en etiquetas, motivos ni referencias", async ({
  page,
}) => {
  const dimensions = await openHealth(page, "?ids-internos=1");
  for (const detail of await dimensions
    .getByText("¿Por qué esta puntuación?")
    .all()) {
    await detail.click();
  }
  await expect(dimensions.getByText("Partida 1.1 · diferencia")).toBeVisible();
  await expect(
    dimensions.getByText("Fin del contrato: fecha contractual"),
  ).toBeVisible();
  await expect(
    dimensions.getByText(/Ver ID completo|Ver identificadores|Ocultar ID/),
  ).toHaveCount(0);
  await expect(dimensions).not.toContainText(
    /\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/i,
  );
  await expect(dimensions).not.toContainText("a1b2…890d");
  const badCode = await openHealth(page, "?ids-internos=2");
  const cost = badCode.getByRole("article", { name: "Coste" });
  await cost.getByText("¿Por qué esta puntuación?").click();
  await expect(cost.getByText("Diferencia de partida (1)")).toBeVisible();
  await expect(badCode).not.toContainText(
    /\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/i,
  );
});

test("Salud: no muestra puntuaciones por encima de los topes de 59 y 39", async ({
  page,
}) => {
  const cards = await openHealth(page, "?topes=validos");
  const register = cards.getByRole("article", { name: "Entregables" });
  const contract = cards.getByRole("article", { name: "Contrato" });
  await expect(register.getByText("59", { exact: true })).toBeVisible();
  await expect(contract.getByText("39", { exact: true })).toBeVisible();
  for (const mode of ["supera-59", "supera-39"]) {
    const invalid = await openHealth(page, `?topes=${mode}`);
    await expect(invalid).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveText(
      /No se pudieron mostrar las dimensiones de salud/,
    );
    await expect(
      page.getByRole("region", { name: "Cobertura de riesgos" }),
    ).toBeVisible();
  }
});

test("Salud: si la fuente no aporta referencias, se explica sin inventarlas", async ({
  page,
}) => {
  const cards = await openHealth(page, "?referencias-ausentes=1");
  const schedule = cards.getByRole("article", { name: "Plazo" });
  await schedule.getByText("¿Por qué esta puntuación?").click();
  await expect(schedule.getByText("10/04/2027")).toBeVisible();
  await expect(
    schedule.getByText(/La fuente contractual no indica el nombre del hito/),
  ).toBeVisible();
  await expect(
    schedule.getByText(/No constan el número y la página de la cláusula/),
  ).toBeVisible();
  await expect(
    schedule.getByText(/No hay código de actividad en el cronograma aprobado/),
  ).toBeVisible();
  await expect(schedule).not.toContainText("FIN-01");
});
