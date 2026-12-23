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

const imported = {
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
      { source_ref: "csv:2", normalized_code: "01", name: "Engineering" },
      {
        source_ref: "csv:3",
        normalized_code: "01.1",
        name: "Design",
        parent_source_ref: "csv:2",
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
    expect(screen.getByText(/depende de csv:2/)).toBeInTheDocument();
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

  it("blocks an invalid source and displays the parser diagnostic with its location", async () => {
    api.parse.mockResolvedValue({
      ...imported,
      status: "INVALID",
      blocking_count: 1,
      diagnostics: [
        {
          severity: "BLOCKING_ERROR",
          source_ref: "csv:3",
          message: "Parent not found",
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
      await screen.findByText(/csv:3: Parent not found/),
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
});
