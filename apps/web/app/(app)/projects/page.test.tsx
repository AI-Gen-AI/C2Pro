/**
 * Test Suite ID: TASK-013
 * Route Coverage: Projects list page
 */
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  fireEvent,
  renderWithProviders,
  screen,
  waitFor,
  within,
} from "@/src/tests/test-utils";
import ProjectsPage from "./page";

const useProjectsMock = vi.fn();
const useUpdateProjectMock = vi.fn();
const useCreateProjectMock = vi.fn();
const useProjectQuickViewSummaryMock = vi.fn();
const useAuthStoreMock = vi.fn();
const pushMock = vi.fn();
const replaceMock = vi.fn();
const searchParamsState = { value: new URLSearchParams() };

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: pushMock,
    replace: replaceMock,
  }),
  useSearchParams: () => searchParamsState.value,
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children: ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

vi.mock("@/hooks/useProjects", () => ({
  useProjects: (...args: unknown[]) => useProjectsMock(...args),
}));

vi.mock("@/hooks/useUpdateProject", () => ({
  useUpdateProject: (...args: unknown[]) => useUpdateProjectMock(...args),
}));

vi.mock("@/hooks/useProjectQuickViewSummary", () => ({
  useProjectQuickViewSummary: (...args: unknown[]) =>
    useProjectQuickViewSummaryMock(...args),
}));

vi.mock("@/lib/api/generated/projects/projects", () => ({
  useCreateProjectApiV1ProjectsPost: (...args: unknown[]) =>
    useCreateProjectMock(...args),
}));

vi.mock("@/stores/auth", () => ({
  useAuthStore: (selector: (state: { token: string | null }) => unknown) =>
    useAuthStoreMock(selector),
}));

vi.mock("@/components/features/projects/LazyProjectDialogs", () => ({
  LazyProjectBatchImportDialog: ({
    open,
    importDraft,
    importPreview,
    onImportDraftChange,
  }: {
    open: boolean;
    importDraft: string;
    importPreview: Array<{ name: string; type: string; code: string }>;
    onImportDraftChange: (value: string) => void;
  }) =>
    open ? (
      <div role="dialog" aria-label="Import projects in bulk">
        <h2>Import projects in bulk</h2>
        <label htmlFor="project-import-rows">Project rows</label>
        <textarea
          id="project-import-rows"
          value={importDraft}
          onChange={(event) => onImportDraftChange(event.target.value)}
        />
        <div>
          {importPreview.length} project row
          {importPreview.length === 1 ? "" : "s"} ready to import
        </div>
        <ul>
          {importPreview.map((row, index) => (
            <li key={`${row.name}-${row.code}-${index}`}>{row.name}</li>
          ))}
        </ul>
      </div>
    ) : null,
  LazyProjectTemplatesDialog: ({
    open,
    selectedTemplate,
    templates,
    onSelectTemplate,
  }: {
    open: boolean;
    selectedTemplate: {
      summary: string;
      phaseFocus: string[];
      tags: string[];
    } | null;
    templates: Array<{ id: string; name: string }>;
    onSelectTemplate: (templateId: string) => void;
  }) =>
    open ? (
      <div role="dialog" aria-label="Start from a project template">
        <h2>Start from a project template</h2>
        {templates.map((template) => (
          <button key={template.id} type="button" onClick={() => onSelectTemplate(template.id)}>
            {template.name}
          </button>
        ))}
        {selectedTemplate ? (
          <div>
            <div>{selectedTemplate.summary}</div>
            {selectedTemplate.phaseFocus.map((item) => (
              <div key={item}>{item}</div>
            ))}
            {selectedTemplate.tags.map((tag) => (
              <div key={tag}>{tag}</div>
            ))}
          </div>
        ) : null}
      </div>
    ) : null,
}));

vi.mock("@/components/ui/dropdown-menu", () => {
  function DropdownMenu({ children }: { children: ReactNode }) {
    return <div>{children}</div>;
  }

  function DropdownMenuTrigger({ children }: { children: ReactNode }) {
    return <>{children}</>;
  }

  function DropdownMenuContent({
    children,
    className,
  }: {
    children: ReactNode;
    className?: string;
  }) {
    return <div className={className}>{children}</div>;
  }

  function DropdownMenuLabel({
    children,
    className,
  }: {
    children: ReactNode;
    className?: string;
  }) {
    return <div className={className}>{children}</div>;
  }

  function DropdownMenuSeparator() {
    return <hr />;
  }

  function DropdownMenuCheckboxItem({
    children,
    checked,
    onCheckedChange,
  }: {
    children: ReactNode;
    checked?: boolean;
    onCheckedChange?: (checked: boolean) => void;
  }) {
    return (
      <label>
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => onCheckedChange?.(event.target.checked)}
        />
        {children}
      </label>
    );
  }

  return {
    DropdownMenu,
    DropdownMenuTrigger,
    DropdownMenuContent,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuCheckboxItem,
  };
});

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

beforeEach(() => {
  pushMock.mockReset();
  replaceMock.mockReset();
  replaceMock.mockImplementation((url: string) => {
    const query = url.includes("?") ? url.split("?")[1] : "";
    searchParamsState.value = new URLSearchParams(query);
  });
  searchParamsState.value = new URLSearchParams();
  useUpdateProjectMock.mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
    error: null,
  });
  useCreateProjectMock.mockReturnValue({
    mutateAsync: vi.fn(),
    isPending: false,
    error: null,
  });
  useProjectQuickViewSummaryMock.mockReturnValue({
    data: null,
    isLoading: false,
    error: null,
  });
});

describe("ProjectsPage real-data boundary", () => {
  it("shows the auth gate while the token is missing", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: null }),
    );
    useProjectsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(screen.getByText(/autenticando/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /^proyectos$/i })).not.toBeInTheDocument();
  });

  it("renders the real empty state instead of seeded demo records", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(
      screen.getByRole("heading", { level: 1, name: /^proyectos$/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/0 proyectos/i)).toBeInTheDocument();
    expect(screen.getByText(/aún no hay proyectos/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/petrochemical plant epc/i),
    ).not.toBeInTheDocument();
  });

  it("shows the loading state while project data is still being fetched", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(screen.getByText(/cargando\.\.\./i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: /^proyectos$/i })).toBeInTheDocument();
  });

  it("renders project rows returned by the backend and exposes the create action", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
        },
        {
          id: "proj-2",
          name: "Airport Retrofit",
          description: null,
          code: "AIR-002",
        },
      ],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(screen.getByRole("link", { name: /north sea platform/i })).toHaveAttribute(
      "href",
      "/projects/proj-1",
    );
    expect(screen.getByText("Active EPC delivery")).toBeInTheDocument();
    expect(screen.getByText("AIR-002")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /nuevo proyecto/i })).toBeInTheDocument();
  });

  it("opens a project creation wizard and keeps next disabled until the required name is provided", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    fireEvent.click(screen.getByRole("button", { name: /nuevo proyecto/i }));

    const wizard = await screen.findByRole("dialog", { name: /crear proyecto/i });
    expect(wizard).toHaveClass("bg-background/95");
    expect(wizard).toHaveClass("shadow-2xl");
    expect(within(wizard).getByText(/paso 1 de 3/i)).toBeInTheDocument();
    expect(within(wizard).getByRole("button", { name: /siguiente paso/i })).toBeDisabled();

    fireEvent.change(within(wizard).getByLabelText(/nombre del proyecto/i), {
      target: { value: "Atlas Ridge" },
    });

    expect(within(wizard).getByRole("button", { name: /siguiente paso/i })).toBeEnabled();
  });

  it("creates a project from the wizard review step and redirects to documents upload", async () => {
    const mutateAsync = vi.fn().mockResolvedValue({ id: "proj-500" });
    useCreateProjectMock.mockReturnValue({
      mutateAsync,
      isPending: false,
      error: null,
    });
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    fireEvent.click(screen.getByRole("button", { name: /nuevo proyecto/i }));

    const wizard = await screen.findByRole("dialog", { name: /crear proyecto/i });
    fireEvent.change(within(wizard).getByLabelText(/nombre del proyecto/i), {
      target: { value: "Atlas Ridge" },
    });
    fireEvent.change(within(wizard).getByLabelText(/código del proyecto/i), {
      target: { value: "ATR-500" },
    });
    fireEvent.change(within(wizard).getByLabelText(/tipo de proyecto/i), {
      target: { value: "epc" },
    });
    fireEvent.click(within(wizard).getByRole("button", { name: /siguiente paso/i }));

    fireEvent.change(within(wizard).getByLabelText(/nombre del cliente/i), {
      target: { value: "Client Corp" },
    });
    fireEvent.change(within(wizard).getByLabelText(/descripción del proyecto/i), {
      target: { value: "Phase one delivery" },
    });
    fireEvent.change(within(wizard).getByLabelText(/moneda/i), {
      target: { value: "USD" },
    });
    fireEvent.click(within(wizard).getByRole("button", { name: /revisar proyecto/i }));

    expect(within(wizard).getByText(/paso 3 de 3/i)).toBeInTheDocument();
    expect(within(wizard).getByText(/atlas ridge/i)).toBeInTheDocument();
    expect(within(wizard).getByText(/client corp/i)).toBeInTheDocument();
    fireEvent.click(within(wizard).getByRole("button", { name: /crear proyecto/i }));

    expect(mutateAsync).toHaveBeenCalledWith({
      data: {
        name: "Atlas Ridge",
        code: "ATR-500",
        description: "Phase one delivery",
        client_name: "Client Corp",
        currency: "USD",
        project_type: "epc",
      },
    });
    await waitFor(() => {
      expect(pushMock).toHaveBeenCalledWith("/projects/proj-500/documents");
    });
  });

  it("allows users to customize visible columns without hiding the project link", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
        },
      ],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(
      screen.getByText(/columnas visibles/i).closest(".rounded-xl"),
    ).toHaveClass("rounded-xl");
    expect(screen.getByRole("columnheader", { name: /proyecto/i })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /descripción/i })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /código/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: /descripción/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /código/i }));

    expect(screen.getByRole("columnheader", { name: /proyecto/i })).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: /descripción/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /código/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Active EPC delivery")).not.toBeInTheDocument();
    expect(screen.queryByText("NSP-001")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /north sea platform/i })).toHaveAttribute(
      "href",
      "/projects/proj-1",
    );
  });

  it("saves custom filter presets and reapplies them after remount", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
        },
        {
          id: "proj-2",
          name: "Airport Retrofit",
          description: "Terminal upgrade",
          code: "AIR-002",
        },
      ],
      isLoading: false,
      error: null,
    });
    const { unmount } = renderWithProviders(<ProjectsPage />);

    fireEvent.change(screen.getByPlaceholderText(/buscar proyectos/i), {
      target: { value: "airport" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: /descripción/i }));
    fireEvent.click(screen.getByRole("button", { name: /guardar filtro/i }));

    const presetDialog = screen.getByRole("dialog", { name: /guardar filtro actual/i });
    expect(presetDialog).toHaveClass("bg-background/95");
    fireEvent.change(within(presetDialog).getByLabelText(/nombre del filtro/i), {
      target: { value: "Airport focus" },
    });
    fireEvent.click(within(presetDialog).getByRole("button", { name: /^guardar filtro$/i }));

    expect(screen.getByRole("button", { name: /airport focus/i })).toBeInTheDocument();
    expect(screen.queryByText(/north sea platform/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /descripción/i })).not.toBeInTheDocument();

    unmount();

    renderWithProviders(<ProjectsPage />);

    fireEvent.change(screen.getByPlaceholderText(/buscar proyectos/i), {
      target: { value: "" },
    });

    expect(screen.getByText(/north sea platform/i)).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /descripción/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /airport focus/i }));

    expect(screen.queryByText(/north sea platform/i)).not.toBeInTheDocument();
    expect(screen.getByText(/airport retrofit/i)).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /descripción/i })).not.toBeInTheDocument();
  });

  it("supports inline editing for project name, description, and code", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
        },
      ],
      isLoading: false,
      error: null,
    });
    const mutateAsync = vi.fn().mockResolvedValue({
      id: "proj-1",
      name: "North Sea Revamp",
      description: "Recovered offshore program",
      code: "NSR-009",
    });
    useUpdateProjectMock.mockReturnValue({
      mutateAsync,
      isPending: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    fireEvent.click(screen.getByRole("button", { name: /editar north sea platform/i }));

    fireEvent.change(screen.getByLabelText(/nombre del proyecto/i), {
      target: { value: "North Sea Revamp" },
    });
    fireEvent.change(screen.getByLabelText(/descripción del proyecto/i), {
      target: { value: "Recovered offshore program" },
    });
    fireEvent.change(screen.getByLabelText(/código del proyecto/i), {
      target: { value: "NSR-009" },
    });

    fireEvent.click(screen.getByRole("button", { name: /guardar cambios del proyecto/i }));

    expect(mutateAsync).toHaveBeenCalledWith({
      projectId: "proj-1",
      data: {
        name: "North Sea Revamp",
        description: "Recovered offshore program",
        code: "NSR-009",
      },
    });

    expect(await screen.findByRole("link", { name: /north sea revamp/i })).toHaveAttribute(
      "href",
      "/projects/proj-1",
    );
    expect(screen.getByText(/recovered offshore program/i)).toBeInTheDocument();
    expect(screen.getByText("NSR-009")).toBeInTheDocument();
  });

  it("opens a backend-backed project quick-view sheet from the project list", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Offshore platform upgrade",
          code: "NSP-001",
          status: "active",
          project_type: "epc",
        },
      ],
      isLoading: false,
      error: null,
    });
    useProjectQuickViewSummaryMock.mockImplementation((projectId: string | null) => ({
      data:
        projectId === "proj-1"
          ? {
              project_id: "proj-1",
              tenant_id: "tenant-1",
              name: "North Sea Platform",
              code: "NSP-001",
              description: "Offshore platform upgrade",
              project_type: "epc",
              status: "active",
              coherence_score: 91,
              client_name: "Harbor Authority",
              open_alert_count: 3,
              critical_alert_count: 1,
              top_alerts: [
                {
                  id: "alert-1",
                  title: "Permit missing",
                  severity: "critical",
                  status: "open",
                  created_at: "2026-04-02T10:00:00Z",
                },
                {
                  id: "alert-2",
                  title: "Budget drift detected",
                  severity: "medium",
                  status: "open",
                  created_at: "2026-04-02T08:00:00Z",
                },
              ],
              updated_at: "2026-04-02T11:00:00Z",
            }
          : null,
      isLoading: false,
      error: null,
    }));

    renderWithProviders(<ProjectsPage />);

    fireEvent.click(
      screen.getByRole("button", { name: /vista rápida de north sea platform/i }),
    );

    const quickViewDialog = screen.getByRole("dialog", {
      name: /vista rápida del proyecto/i,
    });

    expect(quickViewDialog).toHaveClass("bg-background/95");
    expect(quickViewDialog).toHaveClass("shadow-2xl");
    expect(within(quickViewDialog).getByText("North Sea Platform")).toBeInTheDocument();
    expect(within(quickViewDialog).getByText("Harbor Authority")).toBeInTheDocument();
    expect(within(quickViewDialog).getByText(/puntuación de coherencia/i)).toBeInTheDocument();
    expect(within(quickViewDialog).getByText("91")).toBeInTheDocument();
    expect(within(quickViewDialog).getByText(/3 alertas abiertas/i)).toBeInTheDocument();
    expect(within(quickViewDialog).getByText(/1 alerta crítica/i)).toBeInTheDocument();
    expect(within(quickViewDialog).getByText("Permit missing")).toBeInTheDocument();
    expect(within(quickViewDialog).getByText("Budget drift detected")).toBeInTheDocument();
    expect(
      within(quickViewDialog).getByRole("link", { name: /abrir vista completa/i }),
    ).toHaveAttribute("href", "/projects/proj-1");
    expect(
      within(quickViewDialog).getByRole("link", { name: /ver evidencia/i }),
    ).toHaveAttribute("href", "/projects/proj-1/evidence");
  });

  it("toggles between table and kanban project views", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
          status: "active",
        },
        {
          id: "proj-2",
          name: "Airport Retrofit",
          description: "Terminal upgrade",
          code: "AIR-002",
          status: "draft",
        },
      ],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    expect(screen.getByRole("table", { name: /listado de proyectos/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /vista kanban/i }));

    expect(screen.queryByRole("table", { name: /listado de proyectos/i })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /activo/i })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /borrador/i })).toBeInTheDocument();
    expect(screen.getByText(/north sea platform/i)).toBeInTheDocument();
    expect(screen.getByText(/airport retrofit/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /vista de tabla/i }));

    expect(screen.getByRole("table", { name: /listado de proyectos/i })).toBeInTheDocument();
  });

  it("applies advanced search builder filters for status and type with reset support", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
          status: "active",
          project_type: "epc",
        },
        {
          id: "proj-2",
          name: "Airport Retrofit",
          description: "Terminal upgrade",
          code: "AIR-002",
          status: "draft",
          project_type: "building",
        },
        {
          id: "proj-3",
          name: "Port Expansion",
          description: "Marine logistics",
          code: "POR-100",
          status: "active",
          project_type: "maritime",
        },
      ],
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectsPage />);

    fireEvent.change(screen.getByLabelText(/filtro de estado/i), {
      target: { value: "active" },
    });
    fireEvent.change(screen.getByLabelText(/filtro de tipo/i), {
      target: { value: "epc" },
    });

    expect(screen.getByText(/estado:\s*activo/i)).toBeInTheDocument();
    expect(screen.getByText(/tipo:\s*epc/i)).toBeInTheDocument();
    expect(screen.getByText(/north sea platform/i)).toBeInTheDocument();
    expect(screen.queryByText(/airport retrofit/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/port expansion/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /restablecer filtros/i }));

    expect(screen.getByText(/north sea platform/i)).toBeInTheDocument();
    expect(screen.getByText(/airport retrofit/i)).toBeInTheDocument();
    expect(screen.getByText(/port expansion/i)).toBeInTheDocument();
    expect(screen.queryByText(/estado:\s*activo/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/tipo:\s*epc/i)).not.toBeInTheDocument();
  });

  it("exports the current projects list to PDF, Excel, and JSON", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: [
        {
          id: "proj-1",
          name: "North Sea Platform",
          description: "Active EPC delivery",
          code: "NSP-001",
        },
        {
          id: "proj-2",
          name: "Airport Retrofit",
          description: null,
          code: "AIR-002",
        },
      ],
      isLoading: false,
      error: null,
    });

    const popupDocument = {
      write: vi.fn(),
      close: vi.fn(),
    };
    const popupWindow = {
      document: popupDocument,
      focus: vi.fn(),
      print: vi.fn(),
    };
    const openSpy = vi
      .spyOn(window, "open")
      .mockReturnValue(popupWindow as unknown as Window);
    const createObjectUrlSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:projects-export");
    const revokeObjectUrlSpy = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => undefined);
    const appendSpy = vi.spyOn(document.body, "appendChild");
    const removeSpy = vi.spyOn(document.body, "removeChild");
    const anchorClickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);

    renderWithProviders(<ProjectsPage />);

    fireEvent.click(screen.getByRole("button", { name: /exportar pdf/i }));

    expect(openSpy).toHaveBeenCalled();
    expect(popupDocument.write).toHaveBeenCalledWith(
      expect.stringContaining("North Sea Platform"),
    );
    expect(popupWindow.print).toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /exportar excel/i }));
    fireEvent.click(screen.getByRole("button", { name: /exportar json/i }));

    expect(createObjectUrlSpy).toHaveBeenCalledTimes(2);
    expect(anchorClickSpy).toHaveBeenCalledTimes(2);
    expect(appendSpy).toHaveBeenCalled();
    expect(removeSpy).toHaveBeenCalled();
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith("blob:projects-export");
  });

  it("surfaces the backend error instead of rendering demo-backed project rows", () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "real-token" }),
    );
    useProjectsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("401 Unauthorized"),
    });

    renderWithProviders(<ProjectsPage />);

    expect(screen.getByText(/no se pudo cargar el listado/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/petrochemical plant epc/i),
    ).not.toBeInTheDocument();
  });
});
