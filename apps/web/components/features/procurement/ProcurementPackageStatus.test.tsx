import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProcurementPackageView } from "@/lib/api/generated/models";
import { ProcurementPackageStatus } from "./ProcurementPackageStatus";

const { record } = vi.hoisted(() => ({ record: vi.fn() }));
vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  recordProcurementPackageStatusApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdStatusEventsPost:
    record,
}));

const state = {
  id: "evt-1",
  status: "in_transit",
  effective_on: "2026-12-18",
  recorded_at: "2026-12-20T11:30:00Z",
  actor_id: "editor-a",
} as const;
const empty = { id: "pkg-1", current_status: null, status_history: [] };
function mount(
  canEdit: boolean,
  item: Pick<
    ProcurementPackageView,
    "id" | "current_status" | "status_history"
  > = empty,
) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  const refresh = vi.fn().mockResolvedValue(null);
  render(
    <QueryClientProvider client={client}>
      <ProcurementPackageStatus
        item={item}
        asOf="2026-12-23"
        projectId="p-1"
        canEdit={canEdit}
        refresh={refresh}
      />
    </QueryClientProvider>,
  );
  return { refresh, user: userEvent.setup() };
}

beforeEach(() => {
  record.mockReset();
});

describe("Estado de compra", () => {
  it("leaves missing status unknown and offers no editor to a viewer", () => {
    mount(false);
    expect(screen.getByText("Sin estado registrado")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Registrar estado" }),
    ).not.toBeInTheDocument();
  });

  it("displays the stored current status and dated history without exposing actor identifiers", async () => {
    const { user } = mount(false, {
      ...empty,
      current_status: state,
      status_history: [
        state,
        {
          ...state,
          id: "evt-0",
          status: "awarded",
          effective_on: "2026-12-12",
        },
      ],
    });
    expect(screen.getByText(/En tránsito ·/)).toBeInTheDocument();
    await user.click(screen.getByText("Historial de estados (2)"));
    expect(screen.getByText("Adjudicado")).toBeVisible();
    expect(screen.queryByText("editor-a")).not.toBeInTheDocument();
  });

  it("requires a status and actual effective date and reloads after save", async () => {
    record.mockResolvedValue(state);
    const { user, refresh } = mount(true);
    await user.click(screen.getByRole("button", { name: "Registrar estado" }));
    const save = screen.getByRole("button", { name: "Guardar estado" });
    expect(save).toBeDisabled();
    await user.selectOptions(
      screen.getByLabelText("Estado registrado"),
      "in_transit",
    );
    const date = screen.getByLabelText("Fecha efectiva");
    expect(date).toHaveAttribute("placeholder", "dd/mm/aaaa");
    fireEvent.change(date, { target: { value: "31/11/2026" } });
    expect(save).toBeDisabled();
    expect(screen.getByText(/Introduce una fecha válida/)).toBeInTheDocument();
    fireEvent.change(date, { target: { value: "24/12/2026" } });
    expect(save).toBeDisabled();
    fireEvent.change(date, { target: { value: "18/12/2026" } });
    await user.click(save);
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(record).toHaveBeenCalledWith("p-1", "pkg-1", {
      status: "in_transit",
      effective_on: "2026-12-18",
    });
    expect(screen.getByRole("status")).toHaveTextContent("Estado registrado.");
  });

  it("preserves input after the server rejects the write", async () => {
    record.mockRejectedValue(new Error("rejected"));
    const { user, refresh } = mount(true);
    await user.click(screen.getByRole("button", { name: "Registrar estado" }));
    await user.selectOptions(
      screen.getByLabelText("Estado registrado"),
      "in_transit",
    );
    fireEvent.change(screen.getByLabelText("Fecha efectiva"), {
      target: { value: "18/12/2026" },
    });
    await user.click(screen.getByRole("button", { name: "Guardar estado" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Tus datos se conservan",
    );
    expect(screen.getByLabelText("Fecha efectiva")).toHaveValue("18/12/2026");
    expect(refresh).not.toHaveBeenCalled();
  });
});
