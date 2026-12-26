import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { WBSImportEntry } from "./WBSImportEntry";

const api = vi.hoisted(() => ({
  upload: vi.fn(),
  revisions: vi.fn(),
  parse: vi.fn(),
  draft: vi.fn(),
  proposal: vi.fn(),
  context: "session-a",
}));
vi.mock("@/lib/api", () => ({ uploadDocument: api.upload }));
vi.mock("@/lib/api/auth-refresh", () => ({
  getAuthContextKey: () => api.context,
}));
vi.mock("@/lib/api/generated/documents/documents", () => ({
  listDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet:
    api.revisions,
}));
vi.mock("@/lib/api/generated/wbs-import/wbs-import", () => ({
  createWbsImportApiV1ProjectsProjectIdWbsImportsPost: api.parse,
  createWbsImportCandidateApiV1ProjectsProjectIdWbsImportsImportIdCandidatesPost:
    api.draft,
}));

vi.mock("@/lib/api/generated/wbs-proposals/wbs-proposals", () => ({
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost: api.proposal,
}));

const preview = {
  digest: "sha256:proposal",
  proposal: {
    provider: "deterministic",
    profile: "epc",
    nodes: [
      {
        ref: "group",
        name: "Obra y montaje",
        work_package: false,
        origins: [],
      },
      {
        ref: "schedule-leaf",
        name: "Montaje de acero",
        work_package: true,
        origins: [
          {
            family: "schedule",
            revision_id: "schedule-v1",
            locator: "Cronograma!2",
          },
        ],
      },
      {
        ref: "budget-leaf",
        name: "Montaje de acero",
        work_package: true,
        origins: [
          {
            family: "budget",
            revision_id: "budget-v1",
            locator: "Presupuesto!4",
          },
        ],
      },
    ],
  },
};

const imported = {
  snapshot_digest: "sha256:import",
  id: "import-a",
  project_id: "project-a",
  document_id: "doc-a",
  revision_id: "genesis",
  status: "READY",
  row_count: 2,
  blocking_count: 0,
  warning_count: 0,
  diagnostics: [],
  snapshot: {
    rows: [
      { source_ref: "row:2", normalized_code: "01", name: "Engineering" },
      {
        source_ref: "row:3",
        normalized_code: "01.1",
        name: "Design",
        control_level: "work_package",
        parent_source_ref: "row:2",
      },
    ],
  },
};

function choose(file = new File(["code,name,level"], "synthetic.csv")) {
  fireEvent.change(screen.getByLabelText("Archivo de estructura"), {
    target: { files: [file] },
  });
  return file;
}

function load() {
  fireEvent.click(screen.getByRole("button", { name: "Cargar y revisar" }));
}

async function draft() {
  fireEvent.click(
    await screen.findByRole("button", { name: "Crear borrador editable" }),
  );
}

describe("WBS upload and explicit candidate entry", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.context = "session-a";
    api.upload.mockResolvedValue({ id: "doc-a" });
    api.revisions.mockResolvedValue([
      { revision_id: "other", rev_no: 2, is_current: true },
      { revision_id: "genesis", rev_no: 1 },
    ]);
    api.parse.mockResolvedValue(imported);
    api.draft.mockResolvedValue({
      change_set_id: "draft-a",
      status: "DRAFT",
      source_import_id: "import-a",
    });
  });

  it("pins the genesis revision, previews rows and only creates a draft after a separate click", async () => {
    const onDraftCreated = vi.fn();
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={onDraftCreated}
      />,
    );
    const file = choose();
    load();
    expect(await screen.findByText("01: Engineering")).toBeInTheDocument();
    expect(screen.getByText(/depende de Fila 2/)).toBeInTheDocument();
    expect(api.upload).toHaveBeenCalledWith("project-a", file, "wbs");
    expect(api.revisions).toHaveBeenCalledWith(
      "doc-a",
      expect.any(AbortSignal),
    );
    expect(api.parse).toHaveBeenCalledWith(
      "project-a",
      { document_id: "doc-a", revision_id: "genesis" },
      expect.any(AbortSignal),
    );
    expect(api.draft).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Título del borrador"), {
      target: { value: " EPC inicial " },
    });
    await draft();
    expect(await screen.findByText(/Borrador creado/)).toBeInTheDocument();
    expect(api.draft).toHaveBeenCalledExactlyOnceWith(
      "project-a",
      "import-a",
      { title: "EPC inicial" },
      expect.any(AbortSignal),
    );
    expect(onDraftCreated).toHaveBeenCalledExactlyOnceWith("draft-a");
    expect(
      screen.queryByRole("button", { name: "Crear borrador editable" }),
    ).not.toBeInTheDocument();
  });

  async function openCombination() {
    choose();
    load();
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Combinar con mejoras de fuentes aprobadas",
      }),
    );
    const loadSuggestions = screen.getByRole("button", {
      name: "Comparar mejoras",
    });
    expect(loadSuggestions).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tipo de proyecto para comparar"), {
      target: { value: "epc" },
    });
    fireEvent.click(loadSuggestions);
    expect(
      await screen.findByText("Cronograma aprobado: Cronograma!2"),
    ).toBeInTheDocument();
  }

  it("shows source-specific alternatives, requires explicit placement, and creates only one combined draft", async () => {
    api.proposal.mockResolvedValue(preview);
    const onDraftCreated = vi.fn();
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={onDraftCreated}
      />,
    );
    await openCombination();
    expect(
      screen.getByText("Presupuesto aprobado: Presupuesto!4"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Obra y montaje")).not.toBeInTheDocument();
    const create = screen.getByRole("button", {
      name: "Crear un borrador combinado",
    });
    expect(create).toBeDisabled();
    const [first, second] = screen.getAllByRole("combobox", {
      name: /Ubicación de la mejora/,
    });
    expect(first).toHaveValue("");
    expect(second).toHaveValue("");
    expect(
      screen.queryByRole("option", { name: /Bajo .* Design/ }),
    ).not.toBeInTheDocument();
    expect(api.proposal).toHaveBeenCalledExactlyOnceWith(
      "project-a",
      { provider: "deterministic", profile: "epc" },
      expect.any(AbortSignal),
    );
    expect(api.draft).not.toHaveBeenCalled();
    fireEvent.change(first, { target: { value: "row:row:2" } });
    fireEvent.click(create);
    expect(await screen.findByText(/Borrador creado/)).toBeInTheDocument();
    expect(api.draft).toHaveBeenCalledExactlyOnceWith(
      "project-a",
      "import-a",
      {
        title: "WBS: synthetic",
        combination: {
          profile: "epc",
          expected_import_digest: "sha256:import",
          expected_proposal_digest: "sha256:proposal",
          placements: [
            { proposal_ref: "schedule-leaf", parent_import_ref: "row:2" },
          ],
        },
      },
      expect.any(AbortSignal),
    );
    expect(onDraftCreated).toHaveBeenCalledExactlyOnceWith("draft-a");
  });

  it("clears a stale selection and does not fall back to import-only or create without a fresh choice", async () => {
    api.proposal.mockResolvedValue(preview);
    api.draft.mockRejectedValue({
      response: { data: { error_code: "WBS_COMBINATION_STALE_PROPOSAL" } },
    });
    const onDraftCreated = vi.fn();
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={onDraftCreated}
      />,
    );
    await openCombination();
    fireEvent.change(screen.getByLabelText("Ubicación de la mejora 1"), {
      target: { value: "root" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Crear un borrador combinado" }),
    );
    expect(
      await screen.findByText(/Revisa de nuevo las mejoras/),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Ubicación de la mejora 1"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Crear un borrador combinado" }),
    ).toBeDisabled();
    expect(api.draft).toHaveBeenCalledTimes(1);
    expect(onDraftCreated).not.toHaveBeenCalled();
  });

  it.each(["ambiguous", "unexpected-profile"])(
    "keeps the combined draft disabled after a %s preview",
    async (reason) => {
      if (reason === "ambiguous") {
        api.proposal.mockRejectedValue({
          response: { data: { error_code: "WBS_PROPOSAL_AMBIGUOUS_SOURCE" } },
        });
      } else {
        api.proposal.mockResolvedValue({
          ...preview,
          proposal: { ...preview.proposal, profile: "software" },
        });
      }
      render(
        <WBSImportEntry
          projectId="project-a"
          disabled={false}
          onDraftCreated={vi.fn()}
        />,
      );
      choose();
      load();
      fireEvent.click(
        await screen.findByRole("button", {
          name: "Combinar con mejoras de fuentes aprobadas",
        }),
      );
      fireEvent.change(
        screen.getByLabelText("Tipo de proyecto para comparar"),
        { target: { value: "epc" } },
      );
      fireEvent.click(screen.getByRole("button", { name: "Comparar mejoras" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(
        reason === "ambiguous"
          ? "Hay más de una fuente aprobada"
          : "No se pudieron proponer mejoras",
      );
      expect(
        screen.getByRole("button", { name: "Crear un borrador combinado" }),
      ).toBeDisabled();
      expect(api.draft).not.toHaveBeenCalled();
    },
  );

  it("shows explicit root placement and does not repeat a combined write after a lost response", async () => {
    api.proposal.mockResolvedValue(preview);
    api.draft.mockRejectedValue(new Error("connection lost"));
    const created = vi.fn();
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={created}
      />,
    );
    await openCombination();
    fireEvent.change(screen.getByLabelText("Ubicación de la mejora 1"), {
      target: { value: "root" },
    });
    expect(screen.getByText("Ubicación: primer nivel")).toBeInTheDocument();
    const create = screen.getByRole("button", {
      name: "Crear un borrador combinado",
    });
    fireEvent.click(create);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Revisa los cambios de WBS",
    );
    expect(
      screen.queryByRole("button", { name: "Crear un borrador combinado" }),
    ).not.toBeInTheDocument();
    expect(api.draft).toHaveBeenCalledExactlyOnceWith(
      "project-a",
      "import-a",
      expect.objectContaining({
        combination: expect.objectContaining({
          placements: [
            { proposal_ref: "schedule-leaf", parent_import_ref: null },
          ],
        }),
      }),
      expect.any(AbortSignal),
    );
    expect(created).not.toHaveBeenCalled();
  });

  it("blocks an invalid source and displays the parser diagnostic with its location", async () => {
    api.parse.mockResolvedValue({
      ...imported,
      status: "INVALID",
      blocking_count: 1,
      diagnostics: [
        {
          severity: "BLOCKING_ERROR",
          source_ref: "row:4",
          code: "PARENT_UNRESOLVED",
          message: "parent code 'S.9' matches no row",
        },
      ],
    });
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    expect(
      await screen.findByText(
        /Fila 4: el código padre «S\.9» no existe en el archivo\./,
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Crear borrador editable" }),
    ).not.toBeInTheDocument();
    expect(api.draft).not.toHaveBeenCalled();
  });

  it("rejects unsupported or empty files before sending anything", () => {
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose(new File(["example"], "synthetic.pdf"));
    expect(screen.getByRole("alert")).toHaveTextContent("XLSX, CSV o JSON");
    expect(
      screen.getByRole("button", { name: "Cargar y revisar" }),
    ).toBeDisabled();
    choose(new File([], "empty.json"));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(api.upload).not.toHaveBeenCalled();
  });

  it("retries an unconfirmed read without re-uploading the source", async () => {
    api.revisions.mockResolvedValueOnce([]);
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "sin cargarlo de nuevo",
    );
    expect(api.parse).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Reintentar lectura" }));
    expect(await screen.findByText("01: Engineering")).toBeInTheDocument();
    expect(api.upload).toHaveBeenCalledTimes(1);
  });

  it("never previews a response that refers to a different revision", async () => {
    api.parse.mockResolvedValue({ ...imported, revision_id: "other" });
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "no se pudo leer",
    );
    expect(screen.queryByText("01: Engineering")).not.toBeInTheDocument();
  });

  it("does not repeat candidate creation after an ambiguous response", async () => {
    api.draft.mockRejectedValue(new Error("connection lost"));
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    await draft();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Revisa los cambios",
    );
    expect(
      screen.queryByRole("button", { name: "Crear borrador editable" }),
    ).not.toBeInTheDocument();
    expect(api.draft).toHaveBeenCalledTimes(1);
  });

  it("explains when the baseline was approved while the import was being reviewed", async () => {
    api.draft.mockRejectedValue({
      response: { data: { error_code: "WBS_IMPORT_BASELINE_EXISTS" } },
    });
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    await draft();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Esta importación no puede sustituirla",
    );
  });

  it("does not chain a second request after the session changes or the panel disappears", async () => {
    let release!: (value: object) => void;
    api.upload.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    const panel = render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    choose();
    load();
    api.context = "different-tenant";
    await act(async () => {
      release({ id: "doc-a" });
    });
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Cargar y revisar" }),
      ).toBeEnabled(),
    );
    expect(api.revisions).not.toHaveBeenCalled();
    api.upload.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    load();
    panel.unmount();
    await act(async () => {
      release({ id: "doc-a" });
    });
    expect(api.revisions).not.toHaveBeenCalled();
  });

  it("uses singular counts, a custom file button and a downloadable example template", async () => {
    const create = vi.fn(() => "blob:template");
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() });
    api.parse.mockResolvedValue({
      ...imported,
      status: "INVALID",
      row_count: 1,
      warning_count: 1,
      blocking_count: 1,
      diagnostics: [
        {
          severity: "BLOCKING_ERROR",
          code: "NAME_REQUIRED",
          source_ref: "row:5",
          message: "x",
        },
      ],
    });
    render(
      <WBSImportEntry
        projectId="project-a"
        disabled={false}
        onDraftCreated={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Seleccionar archivo" }),
    ).toBeEnabled();
    expect(screen.getByText("Ningún archivo seleccionado")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Descargar plantilla de ejemplo" }),
    ).toHaveAttribute("download", "plantilla-wbs.csv");
    choose();
    load();
    expect(
      await screen.findByText(
        /1 fila · 1 aviso · 1 error que impide crear el borrador/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Fila 5: falta el nombre del elemento\./),
    ).toBeInTheDocument();
  });
});
