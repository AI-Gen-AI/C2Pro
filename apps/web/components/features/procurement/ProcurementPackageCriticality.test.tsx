import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProcurementPackageCriticality } from "./ProcurementPackageCriticality";

const { save } = vi.hoisted(() => ({ save: vi.fn() }));
vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  setPackageCriticalApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCriticalPut:
    save,
}));

function mount(canEdit: boolean, critical = false) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  const refresh = vi.fn().mockResolvedValue(null);
  render(
    <QueryClientProvider client={client}>
      <ProcurementPackageCriticality
        item={{ id: "pkg-1", critical }}
        projectId="p-1"
        canEdit={canEdit}
        refresh={refresh}
      />
    </QueryClientProvider>,
  );
  return { refresh, user: userEvent.setup() };
}

beforeEach(() => {
  save.mockReset();
});

describe("Criticidad del paquete", () => {
  it("muestra el estado guardado y no deja marcar a un lector", () => {
    mount(false, true);
    const box = screen.getByRole("checkbox", { name: /Paquete crítico/ });
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(
      screen.getByText("Solo lectura: tu rol no edita el plan."),
    ).toBeVisible();
  });

  it("marca el paquete como crítico y refresca el plan", async () => {
    save.mockResolvedValue({ id: "pkg-1", critical: true });
    const { refresh, user } = mount(true);
    const box = screen.getByRole("checkbox", { name: /Paquete crítico/ });
    expect(box).not.toBeChecked();
    await user.click(box);
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith("p-1", "pkg-1", { critical: true }),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("avisa cuando no se puede guardar", async () => {
    save.mockRejectedValue(new Error("offline"));
    const { refresh, user } = mount(true);
    await user.click(screen.getByRole("checkbox", { name: /Paquete crítico/ }));
    expect(
      await screen.findByText("No se pudo guardar la criticidad. Vuelve a intentarlo."),
    ).toBeVisible();
    expect(refresh).not.toHaveBeenCalled();
  });
});
