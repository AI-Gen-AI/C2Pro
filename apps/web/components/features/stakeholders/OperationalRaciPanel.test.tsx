/** TS-JV1-OPERATIONAL-RACI-PANEL: isolated presentation tests, no demo or inherited data. */
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  OperationalRaciPanel,
  type ApprovedRaciSnapshot,
} from "./OperationalRaciPanel";

const snapshot: ApprovedRaciSnapshot = {
  baselineId: "internal-baseline-1",
  roles: [
    {
      id: "role-1",
      name: "Dirección de obra",
      origin: "contract",
      source: { clause: "4.2", page: 12 },
    },
    { id: "role-2", name: "Control de calidad", origin: "accepted_proposal" },
  ],
  rows: [
    {
      id: "target-1",
      code: "1.2",
      name: "Montaje de estructura",
      revision: 3,
      assignments: [
        { roleId: "role-1", category: "A" },
        { roleId: "role-2", category: "R" },
      ],
    },
  ],
};

function row() {
  return within(screen.getByRole("row", { name: /Montaje de estructura/ }));
}

function start() {
  fireEvent.click(row().getByRole("button", { name: "Editar fila" }));
}

function change(role: string, value: string) {
  fireEvent.change(row().getByRole("combobox", { name: role }), {
    target: { value },
  });
}

describe("C3 · Roles y matriz RACI", () => {
  it("keeps registration provenance separate and hides internal ids", () => {
    render(
      <OperationalRaciPanel snapshot={snapshot} canEdit onSave={vi.fn()} />,
    );
    expect(screen.getByText("Cláusula 4.2 · página 12")).toBeVisible();
    expect(screen.getByText("Propuesto por C2Pro · aceptado")).toBeVisible();
    expect(
      screen.queryByText(/internal-baseline|role-1|target-1/),
    ).not.toBeInTheDocument();
  });

  it("refuses zero and multiple A; transfers A in a single versioned write", async () => {
    const onSave = vi.fn(async () => ({
      status: "saved" as const,
      revision: 4,
    }));
    render(
      <OperationalRaciPanel snapshot={snapshot} canEdit onSave={onSave} />,
    );
    start();
    const save = row().getByRole("button", { name: "Guardar fila" });
    change("Control de calidad", "A");
    expect(save).toBeDisabled();
    change("Control de calidad", "R");
    change("Dirección de obra", "R");
    expect(save).toBeDisabled();
    change("Control de calidad", "A");
    fireEvent.click(save);
    await waitFor(() =>
      expect(row().getByRole("status")).toHaveTextContent("Fila guardada"),
    );
    expect(onSave).toHaveBeenCalledExactlyOnceWith({
      targetId: "target-1",
      expectedTargetRevisionId: "internal-baseline-1",
      expectedRevision: 3,
      assignments: [
        { roleId: "role-1", category: "R" },
        { roleId: "role-2", category: "A" },
      ],
    });
    start();
    expect(
      row().getByRole("combobox", { name: "Control de calidad" }),
    ).toHaveValue("A");
  });

  it("preserves the edit and prevents resubmission when a write is unconfirmed", async () => {
    const onSave = vi.fn().mockRejectedValueOnce(new Error("transport"));
    render(
      <OperationalRaciPanel snapshot={snapshot} canEdit onSave={onSave} />,
    );
    start();
    change("Control de calidad", "C");
    const save = row().getByRole("button", { name: "Guardar fila" });
    fireEvent.click(save);
    expect(await row().findByRole("alert")).toHaveTextContent(
      "No se pudo confirmar el guardado",
    );
    expect(
      row().getByRole("combobox", { name: "Control de calidad" }),
    ).toHaveValue("C");
    expect(save).toBeDisabled();
  });

  it.each([
    ["conflict", "La fila o su fuente cambió"],
    ["forbidden", "Ya no tienes permiso"],
  ] as const)(
    "reports a %s without applying the draft",
    async (status, message) => {
      const onSave = vi.fn(async () => ({ status }));
      render(
        <OperationalRaciPanel snapshot={snapshot} canEdit onSave={onSave} />,
      );
      start();
      change("Control de calidad", "I");
      const save = row().getByRole("button", { name: "Guardar fila" });
      fireEvent.click(save);
      expect(await row().findByRole("alert")).toHaveTextContent(message);
      expect(save).toBeDisabled();
      expect(
        row().getByRole("combobox", { name: "Control de calidad" }),
      ).toHaveValue("I");
    },
  );

  it("can cancel a draft without sending it", () => {
    const onSave = vi.fn();
    render(
      <OperationalRaciPanel snapshot={snapshot} canEdit onSave={onSave} />,
    );
    start();
    change("Control de calidad", "");
    fireEvent.click(row().getByRole("button", { name: "Cancelar" }));
    start();
    expect(
      row().getByRole("combobox", { name: "Control de calidad" }),
    ).toHaveValue("R");
    expect(onSave).not.toHaveBeenCalled();
  });

  it("invalidates an open editor on baseline change and offers no write in read-only mode", () => {
    const { rerender } = render(
      <OperationalRaciPanel snapshot={snapshot} canEdit onSave={vi.fn()} />,
    );
    start();
    rerender(
      <OperationalRaciPanel
        snapshot={{ ...snapshot, baselineId: "internal-baseline-2" }}
        canEdit
        onSave={vi.fn()}
      />,
    );
    expect(
      row().queryByRole("button", { name: "Guardar fila" }),
    ).not.toBeInTheDocument();
    rerender(
      <OperationalRaciPanel
        snapshot={snapshot}
        canEdit={false}
        onSave={vi.fn()}
      />,
    );
    expect(
      row().queryByRole("button", { name: "Editar fila" }),
    ).not.toBeInTheDocument();
  });

  it("shows an actionable empty state without inventing roles or rows", () => {
    const { rerender } = render(
      <OperationalRaciPanel snapshot={null} canEdit onSave={vi.fn()} />,
    );
    expect(screen.getByText(/Aprueba una WBS/)).toBeVisible();
    rerender(
      <OperationalRaciPanel
        snapshot={{ ...snapshot, roles: [], rows: [] }}
        canEdit
        onSave={vi.fn()}
      />,
    );
    expect(screen.getByText(/Aún no hay roles registrados/)).toBeVisible();
    expect(screen.getByText(/La WBS aprobada no tiene paquetes/)).toBeVisible();
  });
});
