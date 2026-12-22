import {
  render,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement, ReactNode } from "react";
import { AxiosError, type AxiosRequestConfig } from "axios";
import {
  afterAll,
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import type {
  BudgetForecastSummary,
  BudgetLineEvidence,
  BudgetSourceTotal,
} from "@/lib/api/generated/models";
import { apiClient } from "@/lib/api/client";
import { formatBudgetDecimal } from "@/components/features/budget/BudgetForecastView";
import ProjectBudgetPage from "./page";

function renderWithProviders(ui: ReactElement) {
  // This screen uses CSS theme tokens, not the system-theme context. Keep the
  // UI tests independent of matchMedia mocks used by unrelated suites.
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  }
  return render(ui, { wrapper: Wrapper });
}

vi.hoisted(() => vi.resetModules());
const { api, auth, params } = vi.hoisted(() => ({
  api: vi.fn<(request: AxiosRequestConfig) => Promise<unknown>>(),
  auth: vi.fn(),
  params: vi.fn(),
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: auth }));
vi.mock("next/navigation", () => ({ useParams: params }));
const originalAdapter = apiClient.defaults.adapter;
afterAll(() => {
  vi.resetModules();
});

const baseline: BudgetSourceTotal = {
  source: {
    document_id: "doc-old",
    revision_id: "rev-01",
    file: "contratado.xlsx",
    format: "xlsx",
  },
  total: { amount: "100", currency: "EUR" },
  totals_by_currency: [{ amount: "100", currency: "EUR" }],
  line_count: 1,
  is_partial: false,
  exclusions: [],
};
const forecast: BudgetSourceTotal = {
  source: {
    document_id: "doc-forecast",
    revision_id: "rev-02",
    file: "prevision.xlsx",
    format: "xlsx",
  },
  total: { amount: "125", currency: "EUR" },
  totals_by_currency: [{ amount: "125", currency: "EUR" }],
  line_count: 1,
  is_partial: false,
  exclusions: [],
};
const totalDelta = { amount: "25", currency: "EUR", percentage: "25.00" };
const comparable: BudgetForecastSummary = {
  project_id: "project-budget",
  status: "comparable",
  reason: null,
  reason_text: null,
  contracted: baseline,
  forecast,
  deviation: totalDelta,
  top_deviations: [
    {
      item_code: "A.01",
      description: "Hormigón",
      contracted: baseline.total,
      forecast: forecast.total,
      deviation: totalDelta,
      contracted_evidence: {
        ...baseline.source,
        sheet: "Detalle obra",
        cell: "D7",
        locator: "Detalle obra!D7",
      },
      forecast_evidence: {
        ...forecast.source,
        sheet: "Mediciones",
        cell: "C4",
        locator: "Mediciones!C4",
      },
    },
  ],
};
const incomplete: BudgetForecastSummary = {
  ...comparable,
  status: "not_comparable",
  reason: "missing_forecast",
  reason_text: "Falta seleccionar la previsión actualizada.",
  forecast: null,
  deviation: null,
  top_deviations: [],
};
let summary: BudgetForecastSummary;
let writable: boolean;
const docs = {
  items: [
    { id: "doc-forecast", filename: "prevision.xlsx", document_type: "budget" },
    { id: "other", filename: "cronograma.xlsx", document_type: "schedule" },
  ],
  total_count: 2,
  skip: 0,
  limit: 100,
};

beforeEach(() => {
  vi.clearAllMocks();
  // Intercept HTTP locally without mocking the shared client module. This
  // exercises the same URL and body serialization as the app.
  apiClient.defaults.adapter = async (config) => ({
    data: await api({
      url: config.url,
      method: config.method?.toUpperCase(),
      params: config.params,
      data:
        typeof config.data === "string" ? JSON.parse(config.data) : config.data,
    }),
    status: 200,
    statusText: "OK",
    headers: {},
    config,
  });
  summary = comparable;
  writable = true;
  auth.mockReturnValue({ userId: "user-a", orgId: "org-a", isLoaded: true });
  params.mockReturnValue({ id: "project-budget" });
  api.mockImplementation(async (request: AxiosRequestConfig) => {
    if (request.method === "PUT") return comparable;
    if (request.url?.endsWith("/budget/summary")) return summary;
    if (request.url?.endsWith("/auth/me"))
      return { user: { can_edit: writable, is_active: true } };
    if (request.url?.endsWith("/documents")) return docs;
    if (request.url?.endsWith("/revisions"))
      return [
        {
          revision_id: "rev-02",
          rev_no: 2,
          status: "available",
          is_current: true,
        },
      ];
    throw new Error(`Unexpected route ${request.url}`);
  });
});

afterEach(() => {
  apiClient.defaults.adapter = originalAdapter;
});

async function chooseForecast() {
  fireEvent.click(
    await screen.findByRole("button", { name: /^Seleccionar previsión$/i }),
  );
  const dialog = screen.getByRole("dialog");
  expect(
    within(dialog).getByRole("button", { name: "Usar esta revisión" }),
  ).toBeDisabled();
  await within(dialog).findByRole("option", { name: "prevision.xlsx" });
  expect(
    within(dialog).queryByRole("option", { name: "cronograma.xlsx" }),
  ).not.toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Archivo de presupuesto"), {
    target: { value: "doc-forecast" },
  });
  await within(dialog).findByRole("option", { name: /Revisión 2/ });
  fireEvent.change(within(dialog).getByLabelText("Revisión"), {
    target: { value: "rev-02" },
  });
  return dialog;
}

describe("Presupuesto contratado frente a previsión", () => {
  it("renders totals, ranked deviations, and both exact historical sources without pretending the viewer highlights a cell", async () => {
    renderWithProviders(<ProjectBudgetPage />);
    expect(
      await screen.findByRole("heading", {
        name: "Partidas con mayor desviación",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Hormigón" }),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: "Contratado" })).getByText(
        "100,00 EUR",
      ),
    ).toBeInTheDocument();
    expect(
      within(
        screen.getByRole("region", { name: "Desviación total" }),
      ).getByText("+25,00 %"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: /Abrir revisión de contratado.xlsx, Detalle obra!D7/,
      }),
    ).toHaveAttribute(
      "href",
      "/projects/project-budget/evidence?documentId=doc-old&revisionId=rev-01",
    );
    expect(screen.getByText("Mediciones!C4")).toBeInTheDocument();
  });

  it("explains EUR vs USD, retains both totals, and does not show ranked or calculated deviations", async () => {
    summary = {
      ...comparable,
      forecast: {
        ...forecast,
        total: { amount: "125", currency: "USD" },
        totals_by_currency: [{ amount: "125", currency: "USD" }],
      },
      status: "not_comparable",
      reason: "currency_mismatch",
      deviation: null,
      top_deviations: [],
    };
    renderWithProviders(<ProjectBudgetPage />);
    expect(
      await screen.findByRole("heading", { name: "No comparable" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/contratado está en EUR y la previsión en USD/),
    ).toBeInTheDocument();
    expect(screen.getByText("125,00 USD")).toBeInTheDocument();
    expect(screen.getByText("No calculada")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Partidas con mayor desviación" }),
    ).not.toBeInTheDocument();
  });

  it("lists mixed currency totals without an invented aggregate", async () => {
    summary = {
      ...comparable,
      contracted: {
        ...baseline,
        total: null,
        totals_by_currency: [
          { amount: "80", currency: "EUR" },
          { amount: "20", currency: "USD" },
        ],
      },
      status: "not_comparable",
      reason: "mixed_currencies",
      deviation: null,
      top_deviations: [],
    };
    renderWithProviders(<ProjectBudgetPage />);
    const totals = await screen.findByRole("list", {
      name: "Totales de contratado por moneda",
    });
    expect(totals).toHaveTextContent("80,00 EUR");
    expect(totals).toHaveTextContent("20,00 USD");
    expect(
      within(screen.getByRole("region", { name: "Contratado" })).queryByText(
        "100,00 EUR",
      ),
    ).not.toBeInTheDocument();
  });

  it("marks an absent row and absent percentage but preserves BC3 native evidence", async () => {
    const item = comparable.top_deviations[0];
    const bc3: BudgetLineEvidence = {
      ...forecast.source,
      file: "prevision.bc3",
      format: "bc3",
      sheet: null,
      cell: null,
      locator: "BC3:partida:A.01",
    };
    summary = {
      ...comparable,
      top_deviations: [
        {
          ...item,
          contracted: null,
          contracted_evidence: null,
          forecast_evidence: bc3,
          deviation: { ...totalDelta, percentage: null },
        },
      ],
    };
    renderWithProviders(<ProjectBudgetPage />);
    expect(await screen.findByText("Partida ausente")).toBeInTheDocument();
    expect(screen.getByText("Sin base para calcular el %")).toBeInTheDocument();
    expect(screen.getByText("BC3:partida:A.01")).toBeInTheDocument();
  });

  it("distinguishes a comparable zero-change result from incomplete data", async () => {
    summary = {
      ...comparable,
      top_deviations: [],
      deviation: { amount: "0E-6", currency: "EUR", percentage: "0.00" },
    };
    renderWithProviders(<ProjectBudgetPage />);
    expect(
      await screen.findByText(
        "No hay diferencias por partida entre estas revisiones.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("0,00 EUR")).toBeInTheDocument();
    expect(screen.queryByText("No comparable")).not.toBeInTheDocument();
  });

  it("sends only the exact selected forecast revision and displays the returned summary", async () => {
    summary = incomplete;
    renderWithProviders(<ProjectBudgetPage />);
    expect(
      await screen.findByText("Falta seleccionar la previsión actualizada."),
    ).toBeInTheDocument();
    const dialog = await chooseForecast();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Usar esta revisión" }),
    );
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        expect.objectContaining({
          method: "PUT",
          url: "/projects/project-budget/budget/sources/forecast",
          data: { document_id: "doc-forecast", revision_id: "rev-02" },
        }),
      ),
    );
    expect(
      await screen.findByText("Fuente de presupuesto actualizada."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Hormigón" }),
    ).toBeInTheDocument();
  });

  it("keeps a rejected BC3 selection open with an actionable error and no baseline change", async () => {
    summary = incomplete;
    const standard = api.getMockImplementation()!;
    api.mockImplementation((request: AxiosRequestConfig) =>
      request.method === "PUT"
        ? Promise.reject(
            Object.assign(new AxiosError(), {
              response: {
                status: 409,
                data: { detail: { code: "bc3_parsed_lines_not_available" } },
              },
            }),
          )
        : standard(request),
    );
    renderWithProviders(<ProjectBudgetPage />);
    const dialog = await chooseForecast();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Usar esta revisión" }),
    );
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "no tiene partidas parseadas",
    );
    expect(within(dialog).getByLabelText("Revisión")).toHaveValue("rev-02");
    expect(
      screen.queryByText("Fuente de presupuesto actualizada."),
    ).not.toBeInTheDocument();
  });

  it("does not offer source changes to a viewer and does not load legacy by default", async () => {
    writable = false;
    renderWithProviders(<ProjectBudgetPage />);
    await screen.findByRole("heading", {
      name: "Partidas con mayor desviación",
    });
    expect(
      screen.queryByRole("button", { name: /Cambiar contratado/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId("legacy-budget-page")).not.toBeInTheDocument();
  });

  it("renders query failure as a retryable error, not an empty budget", async () => {
    const standard = api.getMockImplementation()!;
    api.mockImplementation((request: AxiosRequestConfig) =>
      request.url?.endsWith("/budget/summary")
        ? Promise.reject(new Error("offline"))
        : standard(request),
    );
    renderWithProviders(<ProjectBudgetPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudo cargar el presupuesto",
    );
    api.mockImplementation(standard);
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(
      await screen.findByRole("heading", { name: "Hormigón" }),
    ).toBeInTheDocument();
  });

  it("does not reuse a prior organization's summary or open source picker", async () => {
    summary = incomplete;
    const { rerender } = renderWithProviders(<ProjectBudgetPage />);
    await chooseForecast();
    const standard = api.getMockImplementation()!;
    let deliver: ((value: BudgetForecastSummary) => void) | undefined;
    api.mockImplementation((request: AxiosRequestConfig) =>
      request.url?.endsWith("/budget/summary")
        ? new Promise<BudgetForecastSummary>((resolve) => {
            deliver = resolve;
          })
        : standard(request),
    );
    auth.mockReturnValue({ userId: "user-b", orgId: "org-b", isLoaded: true });
    rerender(<ProjectBudgetPage />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText("contratado.xlsx")).not.toBeInTheDocument();
    expect(screen.getByText("Cargando presupuesto…")).toBeInTheDocument();
    await waitFor(() =>
      expect(
        api.mock.calls.filter(([request]) =>
          request.url?.endsWith("/budget/summary"),
        ),
      ).toHaveLength(2),
    );
    deliver?.({
      ...incomplete,
      reason: "missing_both_sources",
      reason_text:
        "Selecciona el presupuesto contratado y la previsión actualizada para compararlos.",
      contracted: null,
    });
    await screen.findByText(
      /Selecciona el presupuesto contratado y la previsión/,
    );
  });

  it("pages documents past non-budget files and retries a revision lookup", async () => {
    summary = incomplete;
    const standard = api.getMockImplementation()!;
    let revisionAttempts = 0;
    api.mockImplementation(async (request) => {
      if (request.url?.endsWith("/documents")) {
        if (request.params?.skip === 0)
          return {
            items: [docs.items[1]],
            skip: 0,
            limit: 100,
            total_count: 2,
          };
        return { items: [docs.items[0]], skip: 1, limit: 100, total_count: 2 };
      }
      if (request.url?.endsWith("/revisions") && ++revisionAttempts === 1)
        throw new Error("offline");
      return standard(request);
    });
    renderWithProviders(<ProjectBudgetPage />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Seleccionar previsión" }),
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      await within(dialog).findByRole("button", {
        name: "Cargar más archivos",
      }),
    );
    await within(dialog).findByRole("option", { name: "prevision.xlsx" });
    expect(api).toHaveBeenCalledWith(
      expect.objectContaining({ params: { skip: 1, limit: 100 } }),
    );
    fireEvent.change(within(dialog).getByLabelText("Archivo de presupuesto"), {
      target: { value: "doc-forecast" },
    });
    const retry = await within(dialog).findByRole("button", {
      name: "Reintentar revisiones",
    });
    fireEvent.click(retry);
    expect(
      await within(dialog).findByRole("option", { name: /Revisión 2/ }),
    ).toBeInTheDocument();
  });

  it("withholds editor controls until permission is successfully rechecked", async () => {
    const standard = api.getMockImplementation()!;
    api.mockImplementation((request) =>
      request.url?.endsWith("/auth/me")
        ? Promise.reject(new Error("offline"))
        : standard(request),
    );
    renderWithProviders(<ProjectBudgetPage />);
    const retry = await screen.findByRole("button", {
      name: "Comprobar de nuevo",
    });
    expect(
      screen.queryByRole("button", { name: "Cambiar contratado" }),
    ).not.toBeInTheDocument();
    api.mockImplementation(standard);
    fireEvent.click(retry);
    expect(
      await screen.findByRole("button", { name: "Cambiar contratado" }),
    ).toBeInTheDocument();
  });

  it("keeps the source dialog open during save and reports the source formula location on failure", async () => {
    summary = incomplete;
    const standard = api.getMockImplementation()!;
    let reject: ((error: Error) => void) | undefined;
    api.mockImplementation((request) =>
      request.method === "PUT"
        ? new Promise((_, fail) => {
            reject = fail;
          })
        : standard(request),
    );
    renderWithProviders(<ProjectBudgetPage />);
    const dialog = await chooseForecast();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Usar esta revisión" }),
    );
    expect(
      within(dialog).getByRole("button", { name: "Guardando…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancelar" }),
    ).toBeDisabled();
    await waitFor(() => expect(reject).toBeTypeOf("function"));
    reject?.(
      Object.assign(new AxiosError(), {
        response: {
          status: 409,
          data: {
            detail: { code: "unverified_xlsx_cell", locator: "Hoja!D2" },
          },
        },
      }),
    );
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Ubicación: Hoja!D2",
    );
    expect(
      within(dialog).getByRole("button", { name: "Usar esta revisión" }),
    ).toBeEnabled();
  });

  it("shows partial source subtotals and expandable exclusions without a ranked deviation", async () => {
    summary = {
      ...comparable,
      status: "partial",
      reason: "excluded_rows_or_sheets",
      reason_text:
        "Revisa las exclusiones y selecciona una versión completa para calcular la desviación.",
      forecast: {
        ...forecast,
        total: null,
        is_partial: true,
        exclusions: [
          {
            scope: "sheet",
            sheet: "Acabados",
            locator: "Acabados",
            item_code: null,
            reason: "hidden_sheet",
            reason_text: "La hoja está oculta.",
          },
          {
            scope: "row",
            sheet: "Partidas",
            locator: "Partidas!D3",
            item_code: "A.02",
            reason: "unverified_xlsx_cell",
            reason_text: "La celda contiene una fórmula.",
          },
        ],
      },
      deviation: null,
      top_deviations: [],
    };
    renderWithProviders(<ProjectBudgetPage />);
    await screen.findByRole("heading", { name: "Comparación parcial" });
    const forecastCard = within(
      screen.getByRole("region", { name: "Previsión" }),
    );
    expect(
      forecastCard.getByText("Subtotal de las partidas incluidas"),
    ).toBeInTheDocument();
    expect(forecastCard.getByText("125,00 EUR")).toBeInTheDocument();
    expect(
      forecastCard.getByRole("list", {
        name: "Subtotales de previsión por moneda",
      }),
    ).toBeInTheDocument();
    const details = forecastCard
      .getByText("2 exclusiones en previsión")
      .closest("details")!;
    details.open = true;
    expect(forecastCard.getByText("Hoja: Acabados")).toBeInTheDocument();
    expect(
      forecastCard.getByText("Partida A.02 · Partidas!D3"),
    ).toBeInTheDocument();
    expect(
      forecastCard.getByText("La celda contiene una fórmula."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Partidas con mayor desviación" }),
    ).not.toBeInTheDocument();
  });

  it("explains why an already-selected forecast has no usable total and preserves its identifier", async () => {
    summary = {
      ...incomplete,
      forecast: {
        ...forecast,
        total: null,
        totals_by_currency: [],
        line_count: 0,
        is_partial: true,
        exclusions: [
          {
            scope: "row",
            sheet: "Partidas",
            locator: "Partidas!D2",
            item_code: "A.01",
            reason: "unverified_xlsx_cell",
            reason_text: "La celda contiene una fórmula.",
          },
        ],
      },
      reason: "no_forecast_total",
      reason_text: "Corrige el archivo y selecciona una nueva revisión.",
    };
    renderWithProviders(<ProjectBudgetPage />);
    await screen.findByRole("heading", { name: "No comparable" });
    const forecastCard = within(
      screen.getByRole("region", { name: "Previsión" }),
    );
    expect(forecastCard.getByText("Fuente parcial")).toBeInTheDocument();
    expect(forecastCard.getByText("Sin total utilizable")).toBeInTheDocument();
    expect(screen.getAllByText("Fuente parcial")).toHaveLength(1);
    expect(
      screen.getByText("Corrige el archivo y selecciona una nueva revisión."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "prevision.xlsx" }),
    ).toHaveAttribute("href", expect.stringContaining("revisionId=rev-02"));
    expect(screen.queryByText("0,00 EUR")).not.toBeInTheDocument();
  });

  it("never coerces precision-sensitive amounts through Number", () => {
    expect(formatBudgetDecimal("10000000000000000000.000001")).toBe(
      "10.000.000.000.000.000.000,000001",
    );
    expect(formatBudgetDecimal("-0E-6")).toBe("0,00");
    expect(formatBudgetDecimal("-9.10")).toBe("−9,10");
  });
});
