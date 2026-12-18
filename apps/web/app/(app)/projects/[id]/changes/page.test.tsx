/**
 * Test Suite ID: TS-P0C-WHAT-CHANGED-UI-001
 * What Changed? states each revision honestly: an analysis error or a pending review is never
 * presented as "no material change", and no-change is only shown for a completed comparison.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { render, screen, waitFor, within } from "@/src/tests/test-utils";

const apiClientGetMock = vi.fn();
const timelineMock = vi.fn();
const documentListMock = vi.fn();
const revisionsMock = vi.fn();

const ENDPOINT = "/projects/proj_changes_001/timeline";

beforeEach(() => {
  vi.resetAllMocks();
  documentListMock.mockResolvedValue({ data: { items: [] } });
  revisionsMock.mockResolvedValue({ data: [] });
  apiClientGetMock.mockImplementation((url: string, config?: { params?: { cursor?: string; event_id?: string } }) => {
    if (url === ENDPOINT) return timelineMock(url, config);
    if (url === "/projects/proj_changes_001/documents") return documentListMock(url, config);
    if (/^\/documents\/[^/]+\/revisions$/.test(url)) return revisionsMock(url, config);
    throw new Error(`Unexpected path: ${url}`);
  });
});

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj_changes_001" }),
}));

vi.mock("@/lib/api/client", () => ({
  apiClient: {
    get: (...args: unknown[]) => apiClientGetMock(...args),
  },
}));

import ProjectChangesPage from "./page";

type Item = {
  event_id: string;
  occurred_at: string;
  event_type: string;
  state: "processing" | "ready" | "needs_review" | "error";
  change_cause: "BUSINESS_STATE_CHANGED" | "NEWLY_DISCOVERED" | null;
  confidence: number | null;
  document_id: string | null;
  provenance: { source_revision_id?: string; target_revision_id?: string; diff_engine_version?: string };
  matcher_status?: "current" | "legacy" | "unsupported" | null;
  legacy_matcher?: boolean;
  qualification_reason?: string | null;
  derivation?: "original" | "recomputed" | "reinterpreted" | null;
  derived_from_event_id?: string | null;
  effective?: boolean | null;
  superseded_by_event_id?: string | null;
};

function item(overrides: Partial<Item>): Item {
  return {
    event_id: `evt-${Math.random().toString(36).slice(2)}`,
    occurred_at: "2026-09-14T10:00:00",
    event_type: "revision.changed",
    state: "ready",
    change_cause: null,
    confidence: 0.9,
    document_id: "doc-1",
    provenance: { target_revision_id: "rev-2", diff_engine_version: "p0c-v1" },
    ...overrides,
  };
}

function page(items: Item[], nextCursor: string | null = null) {
  return { data: { items, next_cursor: nextCursor } };
}

function timeline(items: Item[]) {
  timelineMock.mockResolvedValue(page(items));
}

async function cardFor(testId: string) {
  return within(await screen.findByTestId(testId));
}

describe("ProjectChangesPage — honest revision states", () => {
  it("never presents a failed revision analysis as no material change", async () => {
    timeline([item({ event_id: "evt-error", event_type: "revision.analysis_failed", state: "error", confidence: null })]);

    render(<ProjectChangesPage />);

    const card = await cardFor("change-item-evt-error");
    expect(card.getByText("Falló el análisis de la versión")).toBeInTheDocument();
    expect(card.getByText("Error de análisis")).toBeInTheDocument();
    expect(card.queryByText(/no se encontraron cambios relevantes/i)).not.toBeInTheDocument();
    expect(card.queryByText(/^sin cambios$/i)).not.toBeInTheDocument();
  });

  it("never presents a change awaiting review as no material change", async () => {
    timeline([item({ event_id: "evt-review", state: "needs_review" })]);

    render(<ProjectChangesPage />);

    const card = await cardFor("change-item-evt-review");
    expect(card.getByText("El cambio requiere revisión")).toBeInTheDocument();
    expect(card.queryByText(/no se encontraron cambios relevantes/i)).not.toBeInTheDocument();
  });

  it("shows no material change only for a completed comparison without a change cause", async () => {
    timeline([item({ event_id: "evt-none", state: "ready", change_cause: null })]);

    render(<ProjectChangesPage />);

    const card = await cardFor("change-item-evt-none");
    expect(card.getByText("No se encontraron cambios relevantes")).toBeInTheDocument();
    expect(card.getByText("Sin cambios")).toBeInTheDocument();
  });

  it("names business-state changes and newly discovered facts distinctly", async () => {
    timeline([
      item({ event_id: "evt-business", change_cause: "BUSINESS_STATE_CHANGED" }),
      item({ event_id: "evt-new", change_cause: "NEWLY_DISCOVERED" }),
      item({ event_id: "evt-processing", state: "processing", event_type: "revision.ingested", confidence: null, provenance: {} }),
    ]);

    render(<ProjectChangesPage />);

    expect((await cardFor("change-item-evt-business")).getByText("El contenido del proyecto cambió")).toBeInTheDocument();
    expect((await cardFor("change-item-evt-new")).getByText("C2Pro encontró información nueva")).toBeInTheDocument();
    const processing = await cardFor("change-item-evt-processing");
    expect(processing.getByText("Comparando la nueva versión")).toBeInTheDocument();
    expect(processing.getByText("Confianza no disponible")).toBeInTheDocument();
    expect(processing.queryByRole("link")).not.toBeInTheDocument();
  });

  it("states that history could not be loaded instead of showing an empty history", async () => {
    timelineMock.mockRejectedValue(new Error("network down"));

    render(<ProjectChangesPage />);

    expect(await screen.findByText(/no pudimos cargar el historial de cambios/i)).toBeInTheDocument();
    expect(screen.queryByText("Todavía no hay versiones nuevas de ningún documento")).not.toBeInTheDocument();
  });

  it("labels a legacy-matcher comparison as needing review with its reason", async () => {
    timeline([
      item({
        event_id: "evt-legacy",
        state: "needs_review",
        confidence: null,
        change_cause: null,
        matcher_status: "legacy",
        legacy_matcher: true,
        qualification_reason: "Compared by an older matcher (p0c-structural-l1-v1).",
      }),
    ]);

    render(<ProjectChangesPage />);

    const card = await cardFor("change-item-evt-legacy");
    await userEvent.hover(card.getByText("Comparación con un método anterior"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(/revisa los documentos antes de tomar una decisión/i);
    expect(card.getByText("El cambio requiere revisión")).toBeInTheDocument();
  });

  it("labels an unregistered matcher as unverified, never as legacy", async () => {
    timeline([
      item({
        event_id: "evt-unsupported",
        state: "needs_review",
        confidence: null,
        matcher_status: "unsupported",
        legacy_matcher: false,
        qualification_reason: "Compared by an unregistered engine (x-v9).",
      }),
    ]);

    render(<ProjectChangesPage />);

    const card = await cardFor("change-item-evt-unsupported");
    expect(card.getByText("Resultado pendiente de validación")).toBeInTheDocument();
    expect(card.queryByText("Comparación con un método anterior")).not.toBeInTheDocument();
  });

  it("keeps a superseded legacy result visible as history and links to it exactly", async () => {
    timeline([
      item({
        event_id: "evt-legacy-original",
        state: "needs_review",
        matcher_status: "legacy",
        legacy_matcher: true,
        derivation: "original",
        effective: false,
        superseded_by_event_id: "evt-recomputed",
      }),
      item({
        event_id: "evt-recomputed",
        event_type: "revision.recomputed",
        change_cause: "BUSINESS_STATE_CHANGED",
        matcher_status: "current",
        derivation: "recomputed",
        derived_from_event_id: "evt-legacy-original",
        effective: true,
      }),
    ]);

    render(<ProjectChangesPage />);

    const original = await cardFor("change-item-evt-legacy-original");
    expect(original.getByText(/histórico: reemplazado/i)).toBeInTheDocument();
    expect(original.getByText("Comparación con un método anterior")).toBeInTheDocument();
    expect(original.getByRole("link")).toHaveAttribute(
      "href",
      "/projects/proj_changes_001/changes/doc-1/rev-2?event=evt-legacy-original",
    );
    const recomputed = await cardFor("change-item-evt-recomputed");
    expect(recomputed.getByText(/comparación actualizada/i)).toBeInTheDocument();
    expect(recomputed.queryByText(/histórico/i)).not.toBeInTheDocument();
    expect(recomputed.getByRole("link")).toHaveAttribute("href", "/projects/proj_changes_001/changes/doc-1/rev-2");
  });
});


describe("ProjectChangesPage — cursor and feedback", () => {
  it("preserves cards and requests the opaque cursor for the next page", async () => {
    const first = item({ event_id: "evt-first" });
    const second = item({ event_id: "evt-second" });
    timelineMock.mockResolvedValueOnce(page([first], "opaque.+="))
      .mockResolvedValueOnce(page([first, second]));

    render(<ProjectChangesPage />);
    expect(await screen.findByTestId("change-item-evt-first")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Cargar más" }));

    expect(await screen.findByTestId("change-item-evt-second")).toBeVisible();
    expect(screen.getAllByTestId("change-item-evt-first")).toHaveLength(1);
    expect(timelineMock).toHaveBeenNthCalledWith(2, ENDPOINT, expect.objectContaining({ params: { cursor: "opaque.+=" } }));
    expect(screen.queryByRole("button", { name: "Cargar más" })).not.toBeInTheDocument();
  });

  it("keeps the first page and lets the user retry if the next page fails", async () => {
    timelineMock.mockResolvedValueOnce(page([item({ event_id: "evt-first" })], "next"))
      .mockRejectedValueOnce(new Error("failed"))
      .mockResolvedValueOnce(page([item({ event_id: "evt-second" })]));

    render(<ProjectChangesPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Cargar más" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No pudimos cargar más cambios");
    expect(screen.getByTestId("change-item-evt-first")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Cargar más" }));
    expect(await screen.findByTestId("change-item-evt-second")).toBeVisible();
  });

  it("shows loading rather than a false empty state before the first request completes", () => {
    timelineMock.mockImplementation(() => new Promise(() => {}));
    render(<ProjectChangesPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Cargando el historial de cambios");
    expect(screen.queryByText(/todavía no hay versiones nuevas/i)).not.toBeInTheDocument();
  });

  it("shows the requested empty state for an empty timeline", async () => {
    timeline([]);
    render(<ProjectChangesPage />);
    expect(await screen.findByText("Todavía no hay versiones nuevas de ningún documento")).toBeVisible();
  });
});


describe("ProjectChangesPage — document metadata and change totals", () => {
  function documents() {
    documentListMock.mockResolvedValue({ data: { items: [
      { id: "doc-1", filename: "Contrato de ejemplo.pdf", document_type: "contract" },
      { id: "doc-2", filename: "Presupuesto de ejemplo.xlsx", document_type: "budget" },
      { id: "doc-3", filename: "Cronograma de ejemplo.xlsx", document_type: "schedule" },
    ] } });
    revisionsMock.mockResolvedValue({ data: [
      { revision_id: "rev-1", rev_no: 1 }, { revision_id: "rev-2", rev_no: 2 }, { revision_id: "rev-3", rev_no: 3 },
    ] });
  }

  it("shows the API name, translated type, actual comparison versions and a neutral badge", async () => {
    documents();
    timeline([item({ event_id: "test-contract", change_cause: "BUSINESS_STATE_CHANGED", provenance: { source_revision_id: "rev-1", target_revision_id: "rev-3" } }),
      item({ event_id: "test-budget", document_id: "doc-2" }),
      item({ event_id: "test-schedule", document_id: "doc-3" })]);
    render(<ProjectChangesPage />);
    const card = await cardFor("change-item-test-contract");
    expect(await card.findByRole("heading", { name: "Contrato de ejemplo.pdf" })).toBeVisible();
    expect(await card.findByText("Contrato · v3 frente a v1")).toBeVisible();
    expect(card.getByText("Hay cambios")).toHaveClass("bg-secondary");
    expect((await cardFor("change-item-test-budget")).getByText(/Presupuesto ·/)).toBeVisible();
    expect((await cardFor("change-item-test-schedule")).getByText(/Cronograma ·/)).toBeVisible();
  });

  it("requests revisions exactly twice for ten cards about two documents and only reads the document list once", async () => {
    documents();
    timeline(Array.from({ length: 10 }, (_, i) => item({ event_id: `test-${i}`, document_id: i % 2 ? "doc-1" : "doc-2" })));
    render(<ProjectChangesPage />);
    expect(await screen.findAllByText(/frente a la versión anterior/)).toHaveLength(10);
    expect(documentListMock).toHaveBeenCalledExactlyOnceWith("/projects/proj_changes_001/documents", expect.objectContaining({ params: { limit: 100 } }));
    expect(revisionsMock.mock.calls.map(([url]) => url).sort()).toEqual(["/documents/doc-1/revisions", "/documents/doc-2/revisions"]);
  });

  it("makes no detail requests for ten timeline cards with revision links", async () => {
    documents();
    timeline(Array.from({ length: 10 }, (_, i) => item({
      event_id: `test-${i}`,
      document_id: i % 2 ? "doc-1" : "doc-2",
      change_cause: "BUSINESS_STATE_CHANGED",
    })));
    render(<ProjectChangesPage />);
    expect(await screen.findAllByRole("link", { name: "Ver antes, después y alertas" })).toHaveLength(10);
    await waitFor(() => expect(revisionsMock).toHaveBeenCalledTimes(2));
    expect(apiClientGetMock.mock.calls.map(([url]) => url).sort()).toEqual([
      "/documents/doc-1/revisions",
      "/documents/doc-2/revisions",
      "/projects/proj_changes_001/documents",
      ENDPOINT,
    ]);
  });

  it("summarizes loaded comparisons without counting history or newly discovered facts as changes", async () => {
    documents();
    const material = { effective: true, change_cause: "BUSINESS_STATE_CHANGED" } as const;
    timelineMock.mockResolvedValueOnce(page([
      item({ ...material, event_id: "first" }),
      item({ ...material, event_id: "history", effective: false, state: "needs_review" }),
      item({ event_id: "discovery", document_id: "doc-3", change_cause: "NEWLY_DISCOVERED" }),
    ], "cursor")).mockResolvedValueOnce(page([
      item({ ...material, event_id: "second", document_id: "doc-2", state: "needs_review" }),
      item({ ...material, event_id: "third", provenance: { target_revision_id: "rev-3" } }),
      item({ event_id: "review", state: "needs_review" }),
    ]));
    render(<ProjectChangesPage />);
    const summary = () => Array.from(screen.queryByLabelText("Recuento de cambios y revisiones")?.querySelectorAll("dd") ?? [], (element) => element.textContent);
    await waitFor(() => expect(summary()).toEqual(["1", "1", "0"]));
    await userEvent.click(screen.getByRole("button", { name: "Cargar más" }));
    await waitFor(() => expect(summary()).toEqual(["3", "2", "2"]));
    await userEvent.selectOptions(screen.getByLabelText("Documento"), "doc-2");
    expect(screen.queryByTestId("change-item-first")).not.toBeInTheDocument();
    expect(screen.getByTestId("change-item-second")).toBeVisible();
    expect(summary()).toEqual(["1", "1", "1"]);
    expect(revisionsMock.mock.calls.map(([url]) => url).sort()).toEqual(["/documents/doc-1/revisions", "/documents/doc-2/revisions", "/documents/doc-3/revisions"]);
    expect(documentListMock).toHaveBeenCalledTimes(1);
  });

  it("keeps the card and never renders a raw ID when documents or revisions cannot be read", async () => {
    documentListMock.mockRejectedValue(new Error("document not found"));
    revisionsMock.mockRejectedValue(new Error("revision not found"));
    timeline([item({ event_id: "unavailable-result" })]);
    render(<ProjectChangesPage />);
    const card = await cardFor("change-item-unavailable-result");
    expect(card.getByRole("heading", { name: "Documento no disponible" })).toBeVisible();
    expect(card.getByText(/Versión no disponible/)).toBeVisible();
    expect(card.queryByText(/doc-1|rev-2|not found/)).not.toBeInTheDocument();
  });
});
