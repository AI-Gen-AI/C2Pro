/**
 * The B1 -> Resumen chain with the real hook and the real report component: the alert list payload goes in, the
 * 20-control table and the counts come out. This is the DTO coverage that always runs in the Frontend Tests job
 * (the Playwright spec of the same name runs only where the authenticated browser job lists it).
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { B1_DOC, B1_DOC_2, B1_REVISION, b1AutoAccepted, b1List, b1ListTwoDocuments, coverageRows } from "./fixtures/b1-contract";
import { englishFindings } from "./english-sweep";

const alertsMock = vi.hoisted(() => vi.fn());
const queueMock = vi.hoisted(() => vi.fn());

async function renderReport(data: unknown, extra: Record<string, unknown> = {}, documentId: string | null = null) {
  vi.resetModules();
  vi.doMock("@clerk/nextjs", () => ({ useAuth: () => ({ orgId: "o", userId: "u" }) }));
  vi.doMock("@/lib/api/generated/alerts/alerts", () => ({
    useListProjectAlertsApiV1AlertsProjectsProjectIdGet: alertsMock,
  }));
  vi.doMock("@/lib/api/generated/hitl/hitl", () => ({ useListReviewQueueApiV1HitlQueueGet: queueMock }));
  vi.doMock("@/lib/api/generated/hitl-findings/hitl-findings", () => ({
    listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet: vi.fn(),
  }));
  vi.doMock("@tanstack/react-query", () => ({ useQuery: () => ({ data: undefined, isLoading: false, error: null }) }));
  vi.doMock("@/lib/pilot-review/use-finding-decision", () => ({ useFindingDecision: () => vi.fn() }));
  vi.doMock("@/components/features/review/useReviewCapabilities", () => ({ reviewFindingsKey: () => ["k"] }));
  alertsMock.mockReturnValue({ data, isLoading: false, isSuccess: true, isError: false, error: null, ...extra });
  const { usePilotFindings } = await import("@/lib/pilot-review/use-pilot-findings");
  const { DocumentSelector } = await import("@/components/features/pilot/DocumentSelector");
  const { ReviewReport } = await import("@/components/features/pilot/ReviewReport");
  const { AlertsRegister } = await import("@/components/features/pilot/AlertsRegister");
  function Harness() {
    const [chosen, setChosen] = useState<string | null>(documentId);
    const { report, isLoading, error, noAnalysis, documents, needsDocumentChoice, selectedDocumentId } = usePilotFindings("p1", { documentId: chosen });
    return (
      <>
        <DocumentSelector documents={documents} value={chosen ?? selectedDocumentId} onChange={setChosen} required={needsDocumentChoice} />
        <ReviewReport projectId="p1" report={report} isLoading={isLoading} error={error} noAnalysis={noAnalysis}
          awaitingDocument={needsDocumentChoice} />
        {report ? <AlertsRegister key={report.documentId ?? "d"} projectId="p1" report={report} /> : null}
      </>
    );
  }
  return render(<Harness />);
}

const status = (id: string) => screen.getByTestId(`facet-control-${id}`).textContent ?? "";

beforeEach(() => {
  vi.clearAllMocks();
  queueMock.mockReturnValue({ data: undefined, isLoading: false, isSuccess: false, error: null });
});
afterEach(cleanup);

describe("B1 selective_reviews -> Resumen", () => {
  it("0 findings: the 20 controls and an explicit Sin hallazgos state, and the HITL queue is never read", async () => {
    await renderReport(b1List(0, coverageRows({ "EPC-02": "AUSENTE", "EPC-03": "CUBIERTO" })));
    expect(screen.getByTestId("report-no-findings")).toBeInTheDocument();
    expect(screen.getByTestId("controls-facet").querySelectorAll("li")).toHaveLength(20);
    expect(screen.getByTestId("report-controls-summary")).toHaveTextContent("20 controles: 0 con riesgo · 1 ausentes · 1 tratados · 18 sin conclusión");
    expect(status("EPC-02")).toContain("Ausente en el contrato");
    expect(status("EPC-03")).toContain("Tratado sin riesgos detectados");
    expect(status("EPC-01")).toContain("Sin conclusión del análisis");
    expect(queueMock.mock.calls.every((call) => call[1].query.enabled === false)).toBe(true);
  });

  it("38 findings (6 gated): counts reconcile and the statuses are the published ones", async () => {
    await renderReport(b1List(38, coverageRows({ "EPC-01": "CON_RIESGO", "EPC-02": "CUBIERTO" })));
    expect(screen.queryByTestId("report-integrity")).toBeNull();
    expect(screen.getByTestId("report-all-link")).toHaveTextContent("Ver todos los hallazgos (38)");
    expect(status("EPC-01")).toContain("Con riesgo");
    expect(status("EPC-02")).toContain("Tratado sin riesgos detectados");
    expect(screen.getByTestId("report-top-list").querySelectorAll("tbody tr").length).toBeGreaterThanOrEqual(5);
  });

  it("an AUSENTE control without any finding stays Ausente", async () => {
    await renderReport(b1List(2, coverageRows({ "EPC-09": "AUSENTE" })));
    expect(status("EPC-09")).toContain("Ausente en el contrato");
    expect(status("EPC-09")).toMatch(/0$/);
  });

  it("invalid coverage (unknown value, duplicate row, only a few rows) degrades to No evaluado, never to Cubierto", async () => {
    const data = b1List(1, [
      { epc_control_id: "EPC-01", status: "CONFORME" as never },
      { epc_control_id: "EPC-02", status: "CUBIERTO" },
      { epc_control_id: "EPC-02", status: "AUSENTE" },
      { epc_control_id: "EPC-03", status: "CUBIERTO" },
    ]);
    await renderReport(data);
    expect(status("EPC-01")).toContain("Sin conclusión del análisis");
    expect(status("EPC-02")).toContain("Sin conclusión del análisis");
    expect(status("EPC-03")).toContain("Tratado sin riesgos detectados");
    expect(status("EPC-20")).toContain("Sin conclusión del análisis");
  });

  it("finding_count that disagrees with the list is flagged instead of trusted", async () => {
    const data = b1List(3);
    data.selective_reviews[0].finding_count = 5;
    await renderReport(data);
    expect(screen.getByTestId("report-integrity")).toBeInTheDocument();
  });

  it("only the selected revision's findings are shown (revision isolation)", async () => {
    const data = b1List(2);
    data.items.push({ ...b1List(1, coverageRows(), "other-revision").items[0], id: "alien" });
    data.total = 3;
    await renderReport(data);
    expect(screen.getByTestId("report-all-link")).toHaveTextContent("Ver todos los hallazgos (2)");
    expect(B1_REVISION).toBeTruthy();
  });

  it("two documents: the report opens on the latest selective run and the selector switches to the other", async () => {
    const data = b1ListTwoDocuments(3, 2);
    // Document A was analysed last: it wins over the later entry of the list.
    data.items.forEach((item) => {
      if (item.alert_metadata.document_id === B1_DOC) item.created_at = "2026-12-12T10:00:00Z";
    });
    await renderReport(data);
    expect(screen.queryByTestId("document-choice-required")).toBeNull();
    expect(screen.queryByTestId("report-empty")).toBeNull();
    expect(screen.getByLabelText("Documento de la revisión")).toHaveValue(B1_DOC);
    expect(screen.getByTestId("report-all-link")).toHaveTextContent("Ver todos los hallazgos (3)");
    expect(status("EPC-01")).toContain("Con riesgo");
    fireEvent.change(screen.getByLabelText("Documento de la revisión"), { target: { value: B1_DOC_2 } });
    expect(screen.getByTestId("report-all-link")).toHaveTextContent("Ver todos los hallazgos (2)");
    expect(status("EPC-02")).toContain("Ausente en el contrato");
    expect(status("EPC-01")).toContain("Sin conclusión del análisis");
  });

  it("a read error shows the Spanish error and never the HITL queue", async () => {
    await renderReport(undefined, { isSuccess: false, isError: true, error: new Error("Connection refused") });
    expect(screen.getByRole("alert")).toHaveTextContent("No se pudo cargar el informe de revisión");
    expect(queueMock.mock.calls.every((call) => call[1].query.enabled === false)).toBe(true);
  });

  it("Enmienda 1: auto-accepted findings reach Resumen as «Aceptados por C2Pro», with the server counts and the notice", async () => {
    const data = b1List(6, coverageRows({ "EPC-01": "CON_RIESGO" }));
    // 0..1 gated (pending); 2..4 accepted by C2Pro; 5 accepted by C2Pro and then confirmed by the buyer.
    data.items = [
      ...data.items.slice(0, 2),
      ...[2, 3, 4].map((i) => b1AutoAccepted(i)),
      b1AutoAccepted(5, "HUMAN"),
    ] as typeof data.items;
    data.selective_reviews[0].counts = { confirmed_human: 1, accepted_auto: 3, dismissed: 0, pending_decision: 2 };
    await renderReport(data);
    expect(screen.getByTestId("report-auto-accepted")).toHaveTextContent("3");
    expect(screen.getByTestId("report-confirmed")).toHaveTextContent("1");
    expect(screen.getByTestId("report-decision-line")).toHaveTextContent(
      "1 confirmados por ti · 3 aceptados por C2Pro · 0 no proceden · 2 pendientes de tu decisión");
    expect(screen.getAllByTestId("ai-notice").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByTestId("alerts-register")).toBeInTheDocument();
    const register = within(screen.getByTestId("alerts-risk-register"));
    expect(register.getByTestId("risk-status-alert-3")).toHaveTextContent("Aceptado por C2Pro");
    expect(register.getByTestId("risk-status-alert-5")).toHaveTextContent("Confirmado");
    expect(register.getByTestId("risk-confirm-alert-3")).toBeInTheDocument();
    expect(register.queryByTestId("risk-confirm-alert-5")).toBeNull();
  });

  it("33 findings (17 accepted by C2Pro, 16 gated): the card shows the server counts and COMPLETE coverage", async () => {
    const data = b1List(33, coverageRows({ "EPC-01": "CON_RIESGO" }));
    data.items = [
      ...data.items.slice(0, 16), ...Array.from({ length: 17 }, (_, n) => b1AutoAccepted(16 + n)),
    ] as typeof data.items;
    data.selective_reviews[0].counts = { confirmed_human: 0, accepted_auto: 17, dismissed: 0, pending_decision: 16 };
    await renderReport(data);
    expect(screen.getByTestId("report-auto-accepted")).toHaveTextContent("17");
    expect(screen.getByTestId("report-decisions")).toHaveTextContent("16");
    expect(screen.getByTestId("report-decision-line")).toHaveTextContent(
      "0 confirmados por ti · 17 aceptados por C2Pro · 0 no proceden · 16 pendientes de tu decisión");
    expect(screen.queryByTestId("report-legacy-coverage")).toBeNull();
    expect(screen.queryByTestId("report-partial-coverage")).toBeNull();
    expect(screen.queryByTestId("report-integrity")).toBeNull();
    const register = within(screen.getByTestId("alerts-risk-register"));
    expect(register.getByTestId("risk-status-alert-20")).toHaveTextContent("Aceptado por C2Pro");
  });

  it("B1 alerts with no selective_reviews entry never claim a historical result; the accepted rows still count", async () => {
    const data = b1List(6);
    data.items = [...data.items.slice(0, 2), ...[2, 3, 4, 5].map((i) => b1AutoAccepted(i))] as typeof data.items;
    delete (data as { selective_reviews?: unknown }).selective_reviews;
    await renderReport(data);
    expect(screen.queryByTestId("report-legacy-coverage")).toBeNull();
    expect(screen.getByTestId("report-partial-coverage")).toHaveTextContent("Cobertura no acreditada");
    expect(screen.getByTestId("report-auto-accepted")).toHaveTextContent("4");
  });

  it("renders no English text or attribute on the report", async () => {
    const view = await renderReport(b1List(38, coverageRows({ "EPC-01": "CON_RIESGO" })));
    expect(englishFindings(view.container)).toEqual([]);
  });
});
