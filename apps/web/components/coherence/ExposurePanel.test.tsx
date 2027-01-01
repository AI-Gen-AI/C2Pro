import { render, screen, within } from "@/src/tests/test-utils";
import { describe, expect, it } from "vitest";
import type { DashboardSummary, ExposureDimension, ExposurePair, ExposureSummary } from "@/lib/api/contracts";
import { ExposurePanel } from "./ExposurePanel";

const dimensions: ExposureDimension[] = ["SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY"];
const empty: ExposurePair = { validated: null, projected: null, pending_reason: "INSUFFICIENT_EVIDENCE" };
const fixture = (pair: Partial<ExposurePair> = {}): ExposureSummary => ({
  ...empty, ...pair,
  sub_scores: dimensions.map(dimension => ({ dimension, ...empty })),
});
const legacy: DashboardSummary = {
  project_id: "synthetic-project", tenant_id: "synthetic-tenant", coherence_score: 97, global_score: 97,
  sub_scores: { TIME: 96 }, weights_used: {}, alert_count: 0, document_count: 1,
  methodology_version: "v1", last_updated: null,
};
const renderExposure = (exposure: ExposureSummary | null, stale: boolean | undefined = false) =>
  render(<ExposurePanel summary={{ ...legacy, exposure, evaluation_is_stale: stale }} />);

describe("A22 exposure panel — ADR-018 / #1326 synthetic fixtures", () => {
  it("renders an explicit unavailable state when exposure is omitted", () => {
    render(<ExposurePanel summary={legacy} />);
    expect(screen.getByTestId("exposure-panel")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/no disponible.*sin datos/i);
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("DESCONOCIDO");
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("DESCONOCIDO");
  });

  it("keeps all six dimensions in canonical order and distinguishes real zero from unknown", () => {
    const exposure = fixture({ validated: 0, projected: 0, pending_reason: null });
    exposure.sub_scores[0] = { dimension: "SCOPE", validated: 0, projected: 0, pending_reason: null };
    renderExposure(exposure);
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent(/^0$/);
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent(/^0$/);
    expect(screen.getAllByRole("row").slice(1).map(row => row.getAttribute("data-testid")))
      .toEqual(dimensions.map(dimension => "exposure-dimension-" + dimension));
    // Every dimension here has INSUFFICIENT_EVIDENCE from the server: no mapped finding, said once per row.
    expect(within(screen.getByTestId("exposure-dimension-BUDGET")).getByText("Sin hallazgos en esta área")).toBeInTheDocument();
    expect(within(screen.getByTestId("exposure-dimension-BUDGET")).queryByText("DESCONOCIDO")).toBeNull();
    expect(within(screen.getByTestId("exposure-dimension-SCOPE")).getAllByText("0")).toHaveLength(2);
    expect(screen.getByTestId("exposure-panel")).not.toHaveTextContent("97");
    expect(screen.getByTestId("exposure-coverage")).toHaveTextContent(
      "Los resultados se limitan a la documentación analizada; la ausencia de hallazgos no garantiza la ausencia de riesgos.");
    expect(screen.getByTestId("exposure-coverage")).not.toHaveTextContent("DESCONOCIDA");
  });

  it("shows a supported provisional projection despite coverage gaps; preserves independent unknown dimensions", () => {
    const exposure = fixture({ validated: null, projected: 80.5, pending_reason: "COVERAGE_GAPS" });
    exposure.sub_scores[2] = { dimension: "TIME", validated: 75, projected: 80.5, pending_reason: null };
    renderExposure(exposure);
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("PENDIENTE");
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("80.5");
    expect(screen.getByTestId("exposure-reason")).toHaveTextContent("Faltan secciones obligatorias por cubrir");
    expect(screen.getByRole("link", { name: /ver cobertura de documentos/i })).toHaveAttribute("href", "/projects/synthetic-project/documents");
    expect(screen.getByTestId("exposure-dimension-TIME")).toHaveTextContent("75");
    expect(screen.getByTestId("exposure-dimension-LEGAL")).toHaveTextContent("Sin hallazgos en esta área");
  });

  it.each([
    ["PENDING_APPROVAL", "PENDIENTE", "Pendiente de aprobación final"],
    ["EVALUATION_PENDING", "PENDIENTE", "Evaluación actual pendiente"],
    ["CALIBRATION_PENDING", "PENDIENTE", "Sin calibrar"],
    ["INSUFFICIENT_EVIDENCE", "DESCONOCIDO", "Evidencia insuficiente"],
    ["FUTURE_REASON", "DESCONOCIDO", "Sin valor evaluado"],
    [null, "DESCONOCIDO", "Sin valor evaluado"],
  ])("renders withholding reason %s without inventing a number", (reason, state, copy) => {
    renderExposure(fixture({ pending_reason: reason }));
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent(state!);
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent(state!);
    expect(screen.getByTestId("exposure-reason")).toHaveTextContent(copy!);
  });

  it("does not mistake an available validated value for a withheld projected value", () => {
    renderExposure(fixture({ validated: 76, projected: null, pending_reason: "PENDING_APPROVAL" }));
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent(/^76$/);
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("PENDIENTE");
  });

  it.each([true, undefined])("withholds validated values if freshness is stale or unestablished (%s)", (stale) => {
    const exposure = fixture({ validated: 83, projected: null, pending_reason: "EVALUATION_PENDING" });
    exposure.sub_scores[2] = { dimension: "TIME", validated: 83, projected: null, pending_reason: "EVALUATION_PENDING" };
    render(<ExposurePanel summary={{ ...legacy, exposure, evaluation_is_stale: stale }} />);
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("PENDIENTE");
    expect(screen.getByTestId("exposure-dimension-TIME")).not.toHaveTextContent("83");
    expect(screen.getByTestId("exposure-panel")).not.toHaveTextContent("97");
  });

  it("keeps a backend-supplied pending-only projection provisional", () => {
    renderExposure(fixture({ validated: null, projected: 64, pending_reason: "PENDING_APPROVAL" }));
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("PENDIENTE");
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("64");
    expect(screen.getByText("Exposición proyectada · provisional")).toBeInTheDocument();
    expect(screen.queryByText(/confirmar un riesgo no es mitigarlo/i)).toBeNull();
  });

  it("shows the approved copy: title, what it measures, Validada and Proyectada", () => {
    renderExposure(fixture({ validated: 10, projected: 12, pending_reason: null }));
    expect(screen.getByRole("heading", { name: "Exposición del proyecto" })).toBeInTheDocument();
    expect(screen.getByTestId("exposure-explainer")).toHaveTextContent(
      "¿Qué mide? Índice de 0 a 100 que indica el nivel de riesgo identificado en cada área del proyecto; no representa un importe económico ni una probabilidad.");
    expect(screen.getByTestId("exposure-validated-help")).toHaveTextContent(
      "Validada: exposición correspondiente a los riesgos ya aceptados o confirmados.");
    expect(screen.getByTestId("exposure-projected-help")).toHaveTextContent(
      "Proyectada: exposición que incluye también los riesgos identificados pendientes de revisión.");
    expect(screen.queryByText(/independiente de la coherencia/i)).toBeNull();
  });

  it("drops the reason column when no row has a reason, and keeps it for withheld rows", () => {
    const quiet = fixture({ validated: 10, projected: 12, pending_reason: null });
    quiet.sub_scores = dimensions.map(dimension => ({ dimension, validated: 10, projected: 12, pending_reason: null }));
    const { unmount } = renderExposure(quiet);
    expect(screen.queryByText("Motivo de la omisión")).toBeNull();
    unmount();
    const withheld = fixture({ validated: 10, projected: 12, pending_reason: null });
    withheld.sub_scores[1] = { dimension: "BUDGET", validated: null, projected: 5, pending_reason: "PENDING_APPROVAL" };
    renderExposure(withheld);
    expect(screen.getByText("Motivo de la omisión")).toBeInTheDocument();
    expect(screen.getByTestId("exposure-dimension-BUDGET")).toHaveTextContent("PENDIENTE");
  });

  it("keeps PENDIENTE (not «Sin hallazgos») for a dimension whose evaluation is stale", () => {
    const exposure = fixture({ validated: 20, projected: 20, pending_reason: null });
    renderExposure(exposure, true);
    expect(screen.getByTestId("exposure-dimension-SCOPE")).not.toHaveTextContent("Sin hallazgos en esta área");
    expect(screen.getByTestId("exposure-dimension-SCOPE")).toHaveTextContent("DESCONOCIDO");
  });

  it("reads a higher value as worse, and surfaces unscored pending findings and coverage gaps", () => {
    const exposure = {
      ...fixture({ validated: 35, projected: 72, pending_reason: null }),
      unscored_pending_count: 3, coverage_incomplete: true, unexamined_pages: 7,
    };
    renderExposure(exposure);
    expect(screen.getByTestId("exposure-validated")).toHaveClass("text-amber-600");
    expect(screen.getByTestId("exposure-projected")).toHaveClass("text-destructive");
    expect(screen.getByTestId("exposure-unscored")).toHaveTextContent("3 hallazgos pendientes sin gravedad: no incluidos en la proyección.");
    expect(screen.getByTestId("exposure-coverage-incomplete"))
      .toHaveTextContent("Análisis con páginas no examinadas (7): la exposición puede estar infravalorada.");
  });

  it("shows no coverage or unscored notes when the read model does not carry them", () => {
    renderExposure(fixture({ validated: 10, projected: 12, pending_reason: null }));
    expect(screen.queryByTestId("exposure-unscored")).not.toBeInTheDocument();
    expect(screen.queryByTestId("exposure-coverage-incomplete")).not.toBeInTheDocument();
  });

  it.each(["duplicate", "missing", "out-of-range", "inverted", "null"])("withholds malformed wire responses (%s)", defect => {
    const exposure = fixture({ validated: 71, projected: 88, pending_reason: null });
    if (defect === "duplicate") exposure.sub_scores[1].dimension = "SCOPE";
    if (defect === "missing") exposure.sub_scores.pop();
    if (defect === "out-of-range") exposure.projected = -1;
    if (defect === "inverted") exposure.projected = 60;
    renderExposure(defect === "null" ? null : exposure);
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("DESCONOCIDO");
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("DESCONOCIDO");
    expect(screen.getAllByRole("row")).toHaveLength(7);
  });
});
