/**
 * Test Suite ID: TASK-1347
 * Route Coverage: RACI real backend project filter
 */
import { fireEvent, renderWithProviders, screen } from "@/src/tests/test-utils";
import { describe, expect, it, vi } from "vitest";
import RaciPage from "./page";

const useRaciMock = vi.fn();
const useProjectsMock = vi.fn();

vi.mock("@/hooks/useRaci", () => ({
  useRaci: (...args: unknown[]) => useRaciMock(...args),
}));

vi.mock("@/hooks/useProjects", () => ({
  useProjects: (...args: unknown[]) => useProjectsMock(...args),
}));

vi.mock("@/config/env", () => ({
  env: {
    FEATURE_RACI_GENERATION: true,
  },
}));

vi.mock("@/components/ui/select", () => ({
  Select: ({
    value,
    onValueChange,
    children,
  }: {
    value: string;
    onValueChange: (value: string) => void;
    children: React.ReactNode;
  }) => (
    <div>
      <label htmlFor="project-filter">Project Filter</label>
      <select
        id="project-filter"
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
      >
        {children}
      </select>
    </div>
  ),
  SelectTrigger: ({ children }: { children: React.ReactNode }) => children,
  SelectValue: ({ placeholder }: { placeholder?: string }) => <>{placeholder}</>,
  SelectContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  SelectItem: ({
    value,
    children,
  }: {
    value: string;
    children: React.ReactNode;
  }) => <option value={value}>{children}</option>,
}));

describe("RaciPage backend project integration", () => {
  it("switches to a gantt-style timeline view using API-backed sequence and schedule dates", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [
        {
          activity: "Review baseline scope",
          projectManager: "A",
          technicalLead: "R",
          stakeholder: "C",
          contractor: "I",
          sequenceIndex: 2,
          taskCode: "1.2",
          plannedStart: "2026-04-07T00:00:00Z",
          plannedEnd: "2026-04-11T00:00:00Z",
        },
        {
          activity: "Approve marine schedule",
          projectManager: "R",
          technicalLead: "A",
          stakeholder: "C",
          contractor: "I",
          sequenceIndex: 1,
          taskCode: "1.1",
          plannedStart: "2026-04-02T00:00:00Z",
          plannedEnd: "2026-04-05T00:00:00Z",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    fireEvent.click(screen.getByRole("button", { name: "Vista de cronograma" }));

    expect(screen.getByText("Vista de cronograma (Gantt)")).toBeInTheDocument();
    expect(screen.getByText("Review baseline scope")).toBeInTheDocument();
    expect(screen.getByText("Approve marine schedule")).toBeInTheDocument();
    expect(screen.getByText("Secuencia 2 · 1.2")).toBeInTheDocument();
    expect(screen.getByText("Secuencia 1 · 1.1")).toBeInTheDocument();
    expect(screen.getByText("2026-04-07 a 2026-04-11")).toBeInTheDocument();
    expect(screen.getByText("2026-04-02 a 2026-04-05")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Vista de matriz" }));

    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("switches to a mobile-optimized list view that groups assignments by activity", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [
        {
          activity: "Review baseline scope",
          projectManager: "A",
          technicalLead: "R",
          stakeholder: "C",
          contractor: "I",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    fireEvent.click(screen.getByRole("button", { name: "Vista de lista" }));

    expect(screen.getByText("Vista de lista para móvil")).toBeInTheDocument();
    expect(screen.getByText("Review baseline scope")).toBeInTheDocument();
    expect(screen.getByText("Jefe de proyecto · A")).toBeInTheDocument();
    expect(screen.getByText("Responsable técnico · R")).toBeInTheDocument();
    expect(screen.getByText("Interesado · C")).toBeInTheDocument();
    expect(screen.getByText("Contratista · I")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Vista de matriz" }));

    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("detects overloaded stakeholder lanes from the workload analysis", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [
        {
          activity: "Review baseline scope",
          projectManager: "A",
          technicalLead: "R",
          stakeholder: "C",
          contractor: "I",
        },
        {
          activity: "Approve marine schedule",
          projectManager: "R",
          technicalLead: "A",
          stakeholder: "I",
          contractor: "C",
        },
        {
          activity: "Issue permit package",
          projectManager: "C",
          technicalLead: "R",
          stakeholder: "A",
          contractor: "",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    expect(screen.getByText("Detección de conflictos")).toBeInTheDocument();
    expect(screen.getByText("1 carril de interesado sobrecargado")).toBeInTheDocument();
    expect(
      screen.getByText("Responsable técnico supera el umbral de carga segura con una carga de 10."),
    ).toBeInTheDocument();
    expect(screen.getByText("Centra el siguiente reequilibrio en las asignaciones de Responsable técnico.")).toBeInTheDocument();
  });

  it("renders stakeholder workload analysis from the live RACI matrix rows", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [
        {
          activity: "Review baseline scope",
          projectManager: "A",
          technicalLead: "R",
          stakeholder: "C",
          contractor: "I",
        },
        {
          activity: "Approve marine schedule",
          projectManager: "R",
          technicalLead: "A",
          stakeholder: "I",
          contractor: "C",
        },
        {
          activity: "Issue permit package",
          projectManager: "C",
          technicalLead: "R",
          stakeholder: "A",
          contractor: "",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    expect(screen.getByText("Análisis de carga")).toBeInTheDocument();
    expect(screen.getByText("Carril más cargado: Responsable técnico")).toBeInTheDocument();
    expect(screen.getByText("3 asignaciones · carga 8")).toBeInTheDocument();
    expect(screen.getByText("3 asignaciones · carga 10")).toBeInTheDocument();
    expect(screen.getByText("3 asignaciones · carga 6")).toBeInTheDocument();
    expect(screen.getByText("2 asignaciones · carga 2")).toBeInTheDocument();
  });

  it("loads project filter options from the backend and refetches the matrix for the selected project", () => {
    useProjectsMock.mockReturnValue({
      data: [
        { id: "proj-real-1", name: "Hospital Central" },
        { id: "proj-real-2", name: "Port Expansion" },
      ],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockImplementation((projectId?: string) => ({
      data:
        projectId === "proj-real-2"
          ? [
              {
                activity: "Approve marine schedule",
                projectManager: "R",
                technicalLead: "A",
                stakeholder: "C",
                contractor: "I",
                projectId,
              },
            ]
          : [
              {
                activity: "Review baseline scope",
                projectManager: "R",
                technicalLead: "A",
                stakeholder: "C",
                contractor: "I",
              },
            ],
      loading: false,
      error: null,
    }));

    renderWithProviders(<RaciPage />);

    expect(screen.getByRole("option", { name: /hospital central/i })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /port expansion/i })).toBeInTheDocument();
    expect(useRaciMock).toHaveBeenLastCalledWith(undefined);

    fireEvent.change(screen.getByLabelText(/project filter/i), {
      target: { value: "proj-real-2" },
    });

    expect(useRaciMock).toHaveBeenLastCalledWith("proj-real-2");
    expect(screen.getByText(/approve marine schedule/i)).toBeInTheDocument();
  });

  it("opens project-type templates and previews the selected RACI setup", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    fireEvent.click(screen.getByRole("button", { name: "Plantillas RACI" }));

    expect(
      screen.getByText("Parte de una plantilla de responsabilidades por tipo de proyecto"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Macroproyecto EPC/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Reforma industrial/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Infraestructura pública/ }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Infraestructura pública/ }));

    expect(
      screen.getByRole("heading", { name: "Infraestructura pública" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Despliega un modelo RACI preparado para gobernar programas de entrega regulados."),
    ).toBeInTheDocument();
    expect(screen.getByText("Control de permisos")).toBeInTheDocument();
    expect(screen.getByText("Revisión comunitaria")).toBeInTheDocument();
  });

  it("opens the AI auto-assign dialog, generates recommendations, and applies them to the matrix", () => {
    useProjectsMock.mockReturnValue({
      data: [],
      isLoading: false,
      error: null,
    });

    useRaciMock.mockReturnValue({
      data: [
        {
          activity: "Review baseline scope",
          projectManager: "R",
          technicalLead: "A",
          stakeholder: "C",
          contractor: "I",
        },
        {
          activity: "Approve marine schedule",
          projectManager: "C",
          technicalLead: "R",
          stakeholder: "I",
          contractor: "",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<RaciPage />);

    fireEvent.click(screen.getByRole("button", { name: /asignación automática con ia/i }));

    expect(
      screen.getByText(/genera propuestas de responsabilidad según la carga/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/responsable técnico es el objetivo de reequilibrio actual/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /generar propuestas/i }));

    expect(
      screen.getByText(/traslada la responsabilidad de aprobación de review baseline scope/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /aplicar propuestas/i }));

    expect(
      screen.getByText(/propuestas de ia aplicadas a 2 actividades/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/propuestas de ia aplicadas a 2 actividades\. carga de trabajo reequilibrada/i),
    ).toBeInTheDocument();
  });
});
