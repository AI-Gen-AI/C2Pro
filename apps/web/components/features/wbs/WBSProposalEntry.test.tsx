import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WBSProposalPreviewResponse } from "@/lib/api/generated/models";
import { WBSProposalEntry } from "./WBSProposalEntry";

const mocked = vi.hoisted(() => ({ preview: vi.fn(), create: vi.fn(), providers: vi.fn(), createModel: vi.fn(), request: vi.fn() }));
vi.mock("@/lib/api/generated/wbs-proposals/wbs-proposals", () => ({
  wbsProposalProvidersApiV1ProjectsProjectIdWbsProposalsProvidersGet: mocked.providers,
  createWbsFromModelProposalApiV1ProjectsProjectIdWbsProposalsModelCandidatesPost: mocked.createModel,
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost: mocked.preview,
  createWbsFromDeterministicProposalApiV1ProjectsProjectIdWbsProposalsCandidatesPost: mocked.create,
}));

vi.mock("@/lib/api/client", () => ({ orvalApiClient: mocked.request, LONG_REQUEST_TIMEOUT_MS: 120_000 }));

const response: WBSProposalPreviewResponse = {
  digest: "sha256:" + "a".repeat(64),
  proposal: { provider: "deterministic", profile: "software", nodes: [{
    ref: "package-1-1", name: "Integración de datos", work_package: true,
    rationale: "Coincidencia textual sugerida; la equivalencia de alcance no está acreditada.", origins: [
      { family: "schedule", document_id: "d1", revision_id: "r1", locator: "Cronograma!2" },
    ],
  }, {
    ref: "package-1-2", name: "Integración de datos", work_package: true,
    rationale: "Coincidencia textual sugerida; la equivalencia de alcance no está acreditada.", origins: [
      { family: "budget", document_id: "d2", revision_id: "r2", locator: "Presupuesto!2" },
    ],
  }] },
};

function renderEntry() {
  const created = vi.fn();
  const test = render(<WBSProposalEntry projectId="project-1" onDraftCreated={created} />);
  return { ...test, created };
}

async function preview(expectedRows = 2) {
  fireEvent.change(screen.getByLabelText("Tipo de proyecto"), { target: { value: "software" } });
  fireEvent.click(screen.getByRole("button", { name: "Generar propuesta" }));
  expect(await screen.findAllByText("Integración de datos")).toHaveLength(expectedRows);
}

describe("WBSProposalEntry", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocked.providers.mockResolvedValue({ providers: ["deterministic"] });
    mocked.preview.mockResolvedValue(response);
    mocked.create.mockResolvedValue({ change_set_id: "draft-1", revision: 2, status: "DRAFT" });
  });

  it("keeps homonym origins visible as separate rows and drafts only after an explicit click", async () => {
    const { created } = renderEntry();
    await preview();
    expect(mocked.preview).toHaveBeenCalledWith("project-1", { provider: "deterministic", profile: "software" });
    expect(screen.getByText("Cronograma aprobado: Cronograma!2")).toBeVisible();
    expect(screen.getByText("Presupuesto aprobado: Presupuesto!2")).toBeVisible();
    expect(screen.getAllByText(/la equivalencia de alcance no está acreditada/)).toHaveLength(2);
    expect(mocked.create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Crear borrador para editar" }));
    await waitFor(() => expect(created).toHaveBeenCalledWith("draft-1"));
    expect(mocked.create).toHaveBeenCalledWith("project-1", {
      profile: "software", title: "Propuesta inicial · Software", expected_digest: response.digest,
    });
  });

  it("discards a preview without writing", async () => {
    renderEntry();
    await preview();
    fireEvent.click(screen.getByRole("button", { name: "Descartar propuesta" }));
    expect(screen.queryAllByText("Integración de datos")).toHaveLength(0);
    expect(mocked.create).not.toHaveBeenCalled();
  });

  it("makes a stale proposal unavailable instead of retrying the draft", async () => {
    mocked.create.mockRejectedValue({ response: { data: { error_code: "WBS_PROPOSAL_STALE" } } });
    const { created } = renderEntry();
    await preview();
    fireEvent.click(screen.getByRole("button", { name: "Crear borrador para editar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Vuelve a generarla");
    expect(screen.queryByRole("button", { name: "Crear borrador para editar" })).toBeNull();
    expect(created).not.toHaveBeenCalled();
  });

  it("explains when the current approved sources are missing", async () => {
    mocked.preview.mockRejectedValue({ response: { data: { error_code: "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED" } } });
    renderEntry();
    expect(screen.getByRole("button", { name: "Generar propuesta" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tipo de proyecto"), { target: { value: "epc" } });
    fireEvent.click(screen.getByRole("button", { name: "Generar propuesta" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cronograma base y un presupuesto contratado aprobados");
  });

  it("reuses the request ID after an ambiguous model transport failure", async () => {
    mocked.providers.mockResolvedValue({ providers: ["deterministic", "model"] });
    mocked.request.mockRejectedValueOnce(new Error("synthetic timeout")).mockResolvedValue({
      ...response, proposal: { ...response.proposal, provider: "model", nodes: [response.proposal.nodes[0]] },
    });
    renderEntry();
    fireEvent.change(await screen.findByLabelText("Proveedor de propuestas"), { target: { value: "model" } });
    fireEvent.change(screen.getByLabelText("Tipo de proyecto"), { target: { value: "software" } });
    const generate = screen.getByRole("button", { name: "Generar propuesta" });
    fireEvent.click(generate);
    await screen.findByRole("alert");
    fireEvent.click(generate);
    await screen.findByText("Integración de datos");
    expect(mocked.request).toHaveBeenCalledTimes(2);
    expect(mocked.request.mock.calls[0][0].data.request_id).toBe(mocked.request.mock.calls[1][0].data.request_id);
    expect(mocked.createModel).not.toHaveBeenCalled();
  });

  it("lets humans accept, edit or discard each model node before opening a draft", async () => {
    mocked.providers.mockResolvedValue({ providers: ["deterministic", "model"] });
    const first = { ...response.proposal.nodes[0], rationale: "Alcance propuesto para revisión humana." };
    mocked.request.mockResolvedValue({ ...response, proposal: { ...response.proposal, provider: "model", nodes: [
      first,
      { ...first, ref: "p2", parent_ref: first.ref, name: "Pruebas", origins: [
        { ...first.origins[0], locator: "Cronograma!3" },
      ] },
      { ...first, ref: "p3", parent_ref: first.ref, name: "Despliegue", origins: [
        { ...first.origins[0], locator: "Cronograma!4" },
      ] },
    ] } });
    mocked.createModel.mockResolvedValue({ change_set_id: "model-draft", revision: 1, status: "DRAFT" });
    const { created } = renderEntry();
    fireEvent.change(await screen.findByLabelText("Proveedor de propuestas"), { target: { value: "model" } });
    await preview(1);
    expect(screen.getAllByText("Propuesto por C2Pro")).toHaveLength(3);
    for (const [name, locator] of [["Integración de datos", 2], ["Pruebas", 3], ["Despliegue", 4]] as const) {
      expect(screen.getByText(name).closest("li")).toHaveTextContent(`Cronograma!${locator}`);
    }
    expect(screen.getAllByText("Alcance propuesto para revisión humana.")).toHaveLength(3);
    const draft = screen.getByRole("button", { name: "Crear borrador para editar" });
    expect(draft).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Decisión para Integración de datos"), { target: { value: "accept" } });
    fireEvent.change(screen.getByLabelText("Decisión para Pruebas"), { target: { value: "edit" } });
    fireEvent.change(screen.getByLabelText("Editar nombre de Pruebas"), { target: { value: "Pruebas de aceptación" } });
    expect(draft).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Decisión para Despliegue"), { target: { value: "discard" } });
    fireEvent.change(screen.getByLabelText("Decisión para Integración de datos"), { target: { value: "discard" } });
    expect(draft).toBeDisabled();
    expect(screen.getByLabelText("Decisión para Pruebas")).toHaveValue("edit");
    fireEvent.change(screen.getByLabelText("Decisión para Integración de datos"), { target: { value: "accept" } });
    expect(draft).toBeEnabled();
    fireEvent.click(draft);
    await waitFor(() => expect(created).toHaveBeenCalledWith("model-draft"));
    expect(mocked.createModel).toHaveBeenCalledWith("project-1", expect.objectContaining({
      request_id: mocked.request.mock.calls[0][0].data.request_id, expected_digest: response.digest,
      decisions: [{ ref: first.ref, decision: "accept" }, { ref: "p2", decision: "edit", name: "Pruebas de aceptación" },
        { ref: "p3", decision: "discard" }],
    }));
    expect(mocked.create).not.toHaveBeenCalled();
  });

  it("blocks a code-only row without offering draft creation", async () => {
    mocked.preview.mockRejectedValue({ response: { data: { error_code: "WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE" } } });
    renderEntry();
    fireEvent.change(screen.getByLabelText("Tipo de proyecto"), { target: { value: "epc" } });
    fireEvent.click(screen.getByRole("button", { name: "Generar propuesta" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no identifica un alcance utilizable");
    expect(screen.queryByRole("button", { name: "Crear borrador para editar" })).toBeNull();
    expect(mocked.create).not.toHaveBeenCalled();
  });
});
