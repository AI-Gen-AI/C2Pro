/**
 * Test Suite ID: TASK-1486
 * Route Coverage: nested project settings route uses backend project update flow
 */
import { fireEvent, renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import { describe, expect, it, vi } from "vitest";
import ProjectSettingsPage from "./page";

const useParamsMock = vi.fn();
const useProjectMock = vi.fn();
const updateProjectMutateAsyncMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => useParamsMock(),
}));

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

vi.mock("@/hooks/useUpdateProject", () => ({
  useUpdateProject: () => ({
    mutateAsync: (...args: unknown[]) => updateProjectMutateAsyncMock(...args),
    isPending: false,
    error: null,
  }),
}));

describe("ProjectSettingsPage", () => {
  it("loads backend project fields and saves edits through the project update mutation", async () => {
    useParamsMock.mockReturnValue({ id: "proj-real-77" });
    useProjectMock.mockReturnValue({
      data: {
        id: "proj-real-77",
        name: "Atlas Ridge",
        code: "AR-77",
        description: "Phase 1 EPC project",
        project_type: "epc",
        status: "active",
        estimated_budget: 1250000,
        currency: "EUR",
      },
    });
    updateProjectMutateAsyncMock.mockResolvedValue({
      id: "proj-real-77",
      name: "Atlas Ridge Updated",
    });

    renderWithProviders(<ProjectSettingsPage />);

    expect(screen.getByText("Ajustes del proyecto")).toBeInTheDocument();
    expect(screen.getByText(/configure atlas ridge/i)).toBeInTheDocument();
    expect(screen.getByDisplayValue("Atlas Ridge")).toBeInTheDocument();
    expect(screen.getByDisplayValue("AR-77")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Phase 1 EPC project")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/nombre del proyecto/i), {
      target: { value: "Atlas Ridge Updated" },
    });
    fireEvent.change(screen.getByLabelText(/presupuesto estimado/i), {
      target: { value: "1500000" },
    });

    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));

    await waitFor(() => {
      expect(updateProjectMutateAsyncMock).toHaveBeenCalledWith({
        projectId: "proj-real-77",
        data: {
          name: "Atlas Ridge Updated",
          code: "AR-77",
          description: "Phase 1 EPC project",
          project_type: "epc",
          status: "active",
          estimated_budget: 1500000,
          currency: "EUR",
          phase: null,
          expected_version: 1,
        },
      });
    });

    expect(screen.getByText("Ajustes guardados.")).toBeInTheDocument();
  });

  it("shows the saved phase, saves a changed one and lets it be cleared with «Sin indicar»", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    useProjectMock.mockReturnValue({ data: { id: "p1", name: "Atlas", status: "active", phase: "OFERTA", version: 3 } });
    updateProjectMutateAsyncMock.mockClear().mockResolvedValue({});
    renderWithProviders(<ProjectSettingsPage />);
    const select = screen.getByLabelText("Fase del proyecto") as HTMLSelectElement;
    expect(select.value).toBe("OFERTA");
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      "Sin indicar", "Licitación/oferta", "Negociación pre-firma", "Firmado", "Ejecución",
    ]);
    fireEvent.change(select, { target: { value: "NEGOCIACION" } });
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));
    await waitFor(() => expect(updateProjectMutateAsyncMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ data: expect.objectContaining({ phase: "NEGOCIACION", expected_version: 3 }) })));
    fireEvent.change(select, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));
    await waitFor(() => expect(updateProjectMutateAsyncMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ data: expect.objectContaining({ phase: null }) })));
  });

  it("shows uncertainty in Spanish when the save fails without a confirmed server response", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    useProjectMock.mockReturnValue({ data: { id: "p1", name: "Atlas", status: "active", phase: null } });
    updateProjectMutateAsyncMock.mockClear().mockRejectedValue(new Error("409"));
    renderWithProviders(<ProjectSettingsPage />);
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));
    expect(await screen.findByTestId("project-save-error")).toHaveTextContent("No se pudo confirmar si los cambios se guardaron");
    expect(screen.queryByText("Ajustes guardados.")).toBeNull();
  });

  it("on uncertain outcome with fresh refetch, displays cautious message and does not claim all settings saved even if phase matches", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    const refetchMock = vi.fn().mockResolvedValue({
      isSuccess: true,
      isError: false,
      data: { id: "p1", name: "Atlas", status: "active", phase: "NEGOCIACION", version: 3 },
    });
    useProjectMock.mockReturnValue({
      data: { id: "p1", name: "Atlas", status: "active", phase: "NEGOCIACION", version: 3 },
      refetch: refetchMock,
    });
    updateProjectMutateAsyncMock.mockClear().mockRejectedValue(new Error("Network Error"));

    renderWithProviders(<ProjectSettingsPage />);
    // Edit name, leave phase unchanged as NEGOCIACION
    fireEvent.change(screen.getByLabelText(/nombre del proyecto/i), {
      target: { value: "Atlas Edited Name" },
    });
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));

    await waitFor(() => expect(refetchMock).toHaveBeenCalledTimes(1));
    const errorEl = await screen.findByTestId("project-save-error");
    expect(errorEl).toHaveTextContent(
      "No se pudo confirmar el guardado. Se ha consultado el estado del servidor; revisa los ajustes antes de reintentar."
    );
    expect(screen.queryByText("Ajustes guardados.")).toBeNull();
  });

  it("on transport failure where refetch resolves with isError and stale data, ignores stale data and displays uncertainty message", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    const refetchMock = vi.fn().mockResolvedValue({
      isSuccess: false,
      isError: true,
      data: { id: "p1", name: "Atlas", status: "active", phase: "NEGOCIACION", version: 3 },
    });
    useProjectMock.mockReturnValue({
      data: { id: "p1", name: "Atlas", status: "active", phase: "OFERTA", version: 2 },
      refetch: refetchMock,
    });
    updateProjectMutateAsyncMock.mockClear().mockRejectedValue(new Error("Network Error"));

    renderWithProviders(<ProjectSettingsPage />);
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));

    await waitFor(() => expect(refetchMock).toHaveBeenCalledTimes(1));
    const errorEl = await screen.findByTestId("project-save-error");
    expect(errorEl).toHaveTextContent(
      "No se pudo confirmar si los cambios se guardaron debido a un problema de conexión"
    );
    expect(errorEl).not.toHaveTextContent("Se ha consultado el estado del servidor");
    expect(screen.queryByText("Ajustes guardados.")).toBeNull();
  });

  it("treats misleading numeric error string as uncertain rather than confirmed server rejection and attempts refetch", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    const refetchMock = vi.fn().mockResolvedValue({
      isSuccess: true,
      isError: false,
      data: { id: "p1", name: "Atlas", status: "active", phase: "OFERTA", version: 2 },
    });
    useProjectMock.mockReturnValue({
      data: { id: "p1", name: "Atlas", status: "active", phase: "OFERTA", version: 2 },
      refetch: refetchMock,
    });
    // Error message contains "409" but is not an AxiosError with response.status
    updateProjectMutateAsyncMock.mockClear().mockRejectedValue(new Error("Request timed out after 409ms"));

    renderWithProviders(<ProjectSettingsPage />);
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));

    await waitFor(() => expect(refetchMock).toHaveBeenCalledTimes(1));
    const errorEl = await screen.findByTestId("project-save-error");
    expect(errorEl).toHaveTextContent("No se pudo confirmar el guardado");
    expect(errorEl).not.toHaveTextContent("el servidor rechazó los cambios");
    expect(errorEl).not.toHaveTextContent("No se ha cambiado nada");
  });

  it("communicates confirmed server rejection (AxiosError 4xx) without refetching and without absolute no-change claim", async () => {
    useParamsMock.mockReturnValue({ id: "p1" });
    const refetchMock = vi.fn();
    useProjectMock.mockReturnValue({
      data: { id: "p1", name: "Atlas", status: "active", phase: "OFERTA", version: 2 },
      refetch: refetchMock,
    });
    updateProjectMutateAsyncMock.mockClear().mockRejectedValue({
      response: { status: 409, data: { detail: "Version conflict" } },
    });

    renderWithProviders(<ProjectSettingsPage />);
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));

    const errorEl = await screen.findByTestId("project-save-error");
    expect(errorEl).toHaveTextContent("el servidor rechazó los cambios");
    expect(errorEl).not.toHaveTextContent("No se ha cambiado nada");
    expect(refetchMock).not.toHaveBeenCalled();
    expect(screen.queryByText("Ajustes guardados.")).toBeNull();
  });

  it("una recarga en segundo plano no pisa lo que se está escribiendo y avisa de cambios sin guardar", async () => {
    useParamsMock.mockReturnValue({ id: "p2" });
    // El proyecto llega, se escribe en el formulario y después llega otra lectura del
    // servidor con el mismo id: el borrador no puede volver al valor del servidor.
    useProjectMock.mockReturnValue({
      data: { id: "p2", name: "Atlas", status: "active", phase: "OFERTA", version: 2 },
      refetch: vi.fn(),
    });
    renderWithProviders(<ProjectSettingsPage />);

    const name = screen.getByLabelText(/nombre/i);
    expect(screen.queryByTestId("unsaved-changes")).toBeNull();
    fireEvent.change(name, { target: { value: "Atlas renombrado" } });

    // El borrador conserva lo escrito y el formulario avisa de que hay cambios sin guardar.
    await waitFor(() => expect(name).toHaveValue("Atlas renombrado"));
    expect(screen.getByTestId("unsaved-changes")).toBeInTheDocument();

    // Al guardar, el aviso desaparece y no se reinyecta el borrador.
    updateProjectMutateAsyncMock.mockClear().mockResolvedValue({});
    fireEvent.click(screen.getByRole("button", { name: /guardar ajustes del proyecto/i }));
    await waitFor(() => expect(updateProjectMutateAsyncMock).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByTestId("unsaved-changes")).toBeNull());
    expect(name).toHaveValue("Atlas renombrado");
  });
});
