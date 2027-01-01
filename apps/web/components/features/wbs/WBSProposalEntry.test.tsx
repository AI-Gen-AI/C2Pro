import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WBSProposalPreviewResponse } from "@/lib/api/generated/models";
import { WBSProposalEntry } from "./WBSProposalEntry";

const mocked = vi.hoisted(() => ({ preview: vi.fn(), create: vi.fn() }));
vi.mock("@/lib/api/generated/wbs-proposals/wbs-proposals", () => ({
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost: mocked.preview,
  createWbsFromDeterministicProposalApiV1ProjectsProjectIdWbsProposalsCandidatesPost: mocked.create,
}));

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

async function preview() {
  fireEvent.change(screen.getByLabelText("Tipo de proyecto"), { target: { value: "software" } });
  fireEvent.click(screen.getByRole("button", { name: "Generar propuesta" }));
  expect(await screen.findAllByText("Integración de datos")).toHaveLength(2);
}

describe("WBSProposalEntry", () => {
  beforeEach(() => {
    vi.resetAllMocks();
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
