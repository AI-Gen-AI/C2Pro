/**
 * Test Suite ID: JAN-FS-01
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 */
import { describe, expect, it } from "vitest";
import { deriveFirstSession } from "./first-session";
import type { DocumentInfo } from "@/types/document";

type Doc = Pick<DocumentInfo, "type" | "status" | "lifecycleStatus">;

// El backend devuelve `analyzed` como estado de lectura; el tipo del cliente todavía no lo lista.
const analyzedStatus = "analyzed" as unknown as DocumentInfo["status"];
const contractReady: Doc = { type: "contract", status: analyzedStatus, lifecycleStatus: "analyzed" };
const scheduleReady: Doc = { type: "schedule", status: "parsed", lifecycleStatus: "parsed" };
const budgetReady: Doc = { type: "budget", status: "parsed", lifecycleStatus: "parsed" };
const contractAwaiting: Doc = { type: "contract", status: "processing", lifecycleStatus: "review_required" };

function step(state: ReturnType<typeof deriveFirstSession>, key: string) {
  const found = state.steps.find((candidate) => candidate.key === key);
  if (!found) throw new Error(`paso no encontrado: ${key}`);
  return found;
}

describe("primera sesión del comprador", () => {
  it("en un proyecto vacío el primer paso es el contrato y la guía es una bienvenida", () => {
    const session = deriveFirstSession({ projectId: "p1", documents: [] });

    expect(session.started).toBe(false);
    expect(session.complete).toBe(false);
    expect(session.total).toBe(6);
    expect(session.doneCount).toBe(0);
    expect(session.currentKey).toBe("contract");
    expect(step(session, "contract").state).toBe("now");
    expect(session.steps.slice(1).every((candidate) => candidate.state === "later")).toBe(true);
  });

  it("con los tres documentos leídos la revisión queda hecha si no hay nada que decidir", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
    });

    expect(session.started).toBe(true);
    expect(step(session, "contract").state).toBe("done");
    expect(step(session, "schedule").state).toBe("done");
    expect(step(session, "budget").state).toBe("done");
    // Sin hallazgos pendientes no hay nada que aprobar: la guía no manda a nadie a una cola vacía.
    expect(step(session, "review").state).toBe("done");
    expect(session.currentKey).toBe("wbs");
    expect(session.doneCount).toBe(4);
  });

  it("un contrato esperando aprobación deja la revisión pendiente", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractAwaiting, scheduleReady, budgetReady],
    });

    expect(step(session, "contract").state).toBe("now");
    expect(step(session, "review").state).toBe("later");
    expect(session.currentKey).toBe("contract");
  });

  it("con hallazgos sin decidir la revisión no está hecha y dice cuántos quedan", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractAwaiting, scheduleReady, budgetReady],
      selective: true,
      pendingDecisions: 3,
    });

    // El análisis B1 sí se hizo: el contrato cuenta como analizado aunque sus hallazgos esperen.
    expect(step(session, "contract").state).toBe("done");
    expect(step(session, "review").state).toBe("now");
    expect(step(session, "review").hint).toBe("Quedan 3 hallazgos por decidir.");
  });

  it("un documento con error no da la revisión por hecha y dice cuál mirar", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [
        { type: "contract", status: "error", lifecycleStatus: "error" },
        scheduleReady,
        budgetReady,
      ],
      selective: true,
      pendingDecisions: 0,
    });

    expect(step(session, "review").state).toBe("later");
    expect(step(session, "review").hint).toContain("contrato sin analizar");
  });

  it("la estructura de la obra va antes que el plan de compras y el plan avisa de ello", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      selective: true,
      pendingDecisions: 0,
      wbsApproved: false,
      packageCount: 0,
    });

    expect(session.currentKey).toBe("wbs");
    expect(step(session, "wbs").state).toBe("now");
    expect(step(session, "procurement").state).toBe("later");
    expect(step(session, "procurement").hint).toContain("estructura de la obra aprobada");
  });

  it("sin plan leído el último paso no se da por hecho", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      selective: true,
      pendingDecisions: 0,
      wbsApproved: true,
      packageCount: null,
    });

    expect(session.currentKey).toBe("procurement");
    expect(session.complete).toBe(false);
  });

  it("con los hallazgos sin leer la revisión no se da por hecha", () => {
    // Caso del HOLD: pendingDecisions null es «no se sabe», no «cero». Con el resto del proyecto
    // listo, la guía no puede anunciar la primera sesión completada.
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      selective: true,
      pendingDecisions: null,
      wbsApproved: true,
      packageCount: 2,
    });

    expect(step(session, "review").state).not.toBe("done");
    expect(session.complete).toBe(false);
  });

  it("en modo no selectivo los hallazgos sin leer no bloquean la revisión", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      selective: false,
      pendingDecisions: null,
      wbsApproved: true,
      packageCount: 2,
    });

    expect(step(session, "review").state).toBe("done");
    expect(session.complete).toBe(true);
  });

  it("con todo hecho la sesión está completa y sin paso actual", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      selective: true,
      pendingDecisions: 0,
      wbsApproved: true,
      packageCount: 2,
    });

    expect(session.complete).toBe(true);
    expect(session.currentKey).toBeNull();
    expect(session.doneCount).toBe(6);
  });

  it("cada paso lleva a su sección y los documentos al tipo ya elegido", () => {
    const session = deriveFirstSession({ projectId: "p-1", documents: [] });
    const hrefs = Object.fromEntries(session.steps.map((candidate) => [candidate.key, candidate.href]));

    expect(hrefs.contract).toBe("/projects/p-1/documents?subir=contrato");
    expect(hrefs.schedule).toBe("/projects/p-1/documents?subir=cronograma");
    expect(hrefs.budget).toBe("/projects/p-1/documents?subir=presupuesto");
    expect(hrefs.review).toBe("/projects/p-1/review");
    expect(hrefs.wbs).toBe("/projects/p-1/wbs");
    expect(hrefs.procurement).toBe("/projects/p-1/procurement-plan");
  });

  it("un contrato en proceso no se pide otra vez: dice que se está leyendo y lleva a la revisión", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [
        { type: "contract", status: "processing", lifecycleStatus: "processing" },
        scheduleReady,
        budgetReady,
      ],
    });

    const contract = step(session, "contract");
    expect(contract.state).toBe("now");
    expect(contract.title).toBe("Contrato en proceso");
    expect(contract.actionLabel).toBe("Seguir en la revisión");
    expect(contract.href).toBe("/projects/p1/review");
    expect(contract.hint).toContain("No hace falta subirlo otra vez");
  });

  it("un contrato pendiente de aprobar tampoco se pide otra vez: lleva a la revisión", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractAwaiting, scheduleReady, budgetReady],
    });

    const contract = step(session, "contract");
    expect(contract.title).toBe("Contrato por aprobar");
    expect(contract.actionLabel).toBe("Revisar y aprobar");
    expect(contract.href).toBe("/projects/p1/review");
    expect(contract.title).not.toContain("Sube");
  });

  it("mientras se leen las decisiones no se afirma que no quede nada por decidir", () => {
    const loading = deriveFirstSession({
      projectId: "p1",
      documents: [contractAwaiting, scheduleReady, budgetReady],
      alertsState: "loading",
    });

    // Mientras la lectura no llega el contrato está leído, pero la guía no invita a subirlo de nuevo.
    expect(step(loading, "contract").title).toBe("Contrato por aprobar");
    expect(step(loading, "contract").hint).toBe("Comprobando si queda algo por decidir.");
    expect(step(loading, "review").state).not.toBe("done");
    expect(loading.complete).toBe(false);
  });

  it("si la lectura de decisiones falla, la guía lo dice y no da la revisión por hecha", () => {
    const failed = deriveFirstSession({
      projectId: "p1",
      documents: [contractAwaiting, scheduleReady, budgetReady],
      selective: false,
      pendingDecisions: null,
      alertsState: "error",
      wbsApproved: true,
      packageCount: 2,
    });

    expect(step(failed, "contract").hint).toBe(
      "No se pudo comprobar si queda algo por decidir: ábrela y decídelo ahí.",
    );
    expect(step(failed, "review").state).not.toBe("done");
    expect(failed.complete).toBe(false);
  });

  it("con los tres documentos listos, la estructura aprobada y un paquete, la lectura en curso impide completar", () => {
    // Sin la lectura de decisiones hecha, `selective` llega como false y todo lo demás está listo:
    // la guía no puede anunciar la primera sesión completada.
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      alertsState: "loading",
      wbsApproved: true,
      packageCount: 1,
    });

    expect(step(session, "review").state).not.toBe("done");
    expect(step(session, "review").hint).toBe("Comprobando si queda algo por decidir.");
    expect(session.complete).toBe(false);
  });

  it("con lo mismo y la lectura caída tampoco se completa, y el paso lo dice", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      alertsState: "error",
      wbsApproved: true,
      packageCount: 1,
    });

    expect(step(session, "review").state).not.toBe("done");
    expect(step(session, "review").hint).toBe(
      "No se pudo comprobar si queda algo por decidir: ábrela y decídelo ahí.",
    );
    expect(session.complete).toBe(false);
  });

  it("con la lectura hecha y sin decisiones pendientes sí se completa", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [contractReady, scheduleReady, budgetReady],
      alertsState: "ready",
      selective: true,
      pendingDecisions: 0,
      wbsApproved: true,
      packageCount: 1,
    });

    expect(step(session, "review").state).toBe("done");
    expect(session.complete).toBe(true);
    expect(session.doneCount).toBe(6);
  });

  it("un documento que no está sí se pide: el botón sube ese tipo", () => {
    const session = deriveFirstSession({ projectId: "p1", documents: [] });

    expect(step(session, "contract").title).toBe("Sube el contrato");
    expect(step(session, "contract").actionLabel).toBe("Subir el contrato");
    expect(step(session, "contract").href).toBe("/projects/p1/documents?subir=contrato");
  });

  it("un contrato que no se pudo analizar dice el motivo antes de volver a subirlo", () => {
    const session = deriveFirstSession({
      projectId: "p1",
      documents: [
        { type: "contract", status: "error", lifecycleStatus: "error" },
        scheduleReady,
        budgetReady,
      ],
    });

    const contract = step(session, "contract");
    expect(contract.state).toBe("now");
    expect(contract.href).toBe("/projects/p1/documents?subir=contrato");
    expect(contract.hint).toContain("mira el motivo en Documentos");
  });

  it("el identificador del proyecto se codifica en los enlaces", () => {
    const session = deriveFirstSession({ projectId: "a b", documents: [] });
    expect(step(session, "review").href).toBe("/projects/a%20b/review");
  });

  it("ningún texto de la guía usa jerga interna ni identificadores", () => {
    const session = deriveFirstSession({ projectId: "p1", documents: [] });
    const copy = session.steps.map((candidate) => `${candidate.title} ${candidate.description}`).join(" ");

    expect(copy).not.toMatch(/HITL|endpoint|token|UUID|id\b/i);
  });
});
