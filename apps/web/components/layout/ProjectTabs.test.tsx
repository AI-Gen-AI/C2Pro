import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@/src/tests/test-utils";
import { ProjectTabs } from "./ProjectTabs";
import { ProjectSectionTabs } from "./ProjectSectionTabs";

const BASE = "/projects/proj_demo_001";
let pathname = BASE;
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));
const mockEnv = vi.hoisted(() => ({ FEATURE_PHASE2_MODULES: false }));
vi.mock("@/config/env", () => ({ env: mockEnv }));

const sidebar = () => screen.getByRole("navigation", { name: "Pestañas del proyecto" });
const toggle = () => screen.getByRole("button", { name: /^Menú del proyecto/ });

beforeEach(() => {
  pathname = BASE;
  mockEnv.FEATURE_PHASE2_MODULES = false;
});

describe("ProjectTabs", () => {
  it("puts the project sidebar links in order and keeps the settings icon outside the list", () => {
    render(<ProjectTabs projectId="proj_demo_001" />);
    expect(within(sidebar()).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Resumen", "Alertas", "Revisión", "Coherencia", "Salud", "Presupuesto", "Plazos y cambios", "WBS", "Compras", "Documentos", "Informes",
    ]);
    expect(within(sidebar()).getByRole("link", { name: "Salud" })).toHaveAttribute("href", `${BASE}/analysis`);
    expect(within(sidebar()).getByRole("link", { name: "Plazos y cambios" })).toHaveAttribute("href", `${BASE}/schedule/changes`);
    expect(within(sidebar()).queryByRole("link", { name: "Ajustes" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ajustes" })).toHaveAttribute("href", `${BASE}/settings`);
  });

  it.each([
    ["/", "Resumen"],
    ["/alerts", "Alertas"],
    ["/analysis", "Salud"],
    ["/budget", "Presupuesto"],
    ["/procurement-plan", "Compras"],
    ["/documents/doc/n4-findings", "Documentos"],
    ["/evidence", "Documentos"],
    ["/schedule/changes/doc/rev", "Plazos y cambios"],
    ["/schedule/milestones", "Plazos y cambios"],
    ["/changes/doc/rev", "Plazos y cambios"],
    ["/settings", "Ajustes"],
  ])("marks the active section at %s", (suffix, expected) => {
    pathname = `${BASE}${suffix}`;
    render(<ProjectTabs projectId="proj_demo_001" />);
    expect(screen.getAllByRole("link", { current: "page" })).toEqual([screen.getByRole("link", { name: expected })]);
  });

  it("can toggle the mobile menu using the keyboard and closes it on route changes", async () => {
    const user = userEvent.setup();
    const view = render(<ProjectTabs projectId="proj_demo_001" />);
    const nav = sidebar();
    expect(toggle()).toHaveAttribute("aria-controls", nav.id);
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(nav).toHaveClass("hidden", "xl:block");
    toggle().focus();
    await user.keyboard("{Enter}");
    expect(toggle()).toHaveAttribute("aria-expanded", "true");
    expect(nav).not.toHaveClass("hidden");
    await user.click(toggle());
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle());
    pathname = `${BASE}/alerts`;
    view.rerender(<ProjectTabs projectId="proj_demo_001" />);
    expect(toggle()).toHaveAccessibleName(/Alertas/);
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(sidebar()).toHaveClass("hidden");
  });
});

describe("ProjectSectionTabs", () => {
  it.each([
    ["/schedule/changes/doc/rev", "¿Qué cambió?"],
    ["/schedule/milestones", "Hitos y plazos"],
  ])("shows both time tabs and highlights the selected one at %s", (suffix, selected) => {
    pathname = `${BASE}${suffix}`;
    render(<ProjectSectionTabs projectId="proj_demo_001" />);
    const nav = screen.getByRole("navigation", { name: "Plazos y cambios" });
    expect(within(nav).getAllByRole("link").map((link) => link.textContent)).toEqual(["¿Qué cambió?", "Hitos y plazos"]);
    expect(within(nav).getByRole("link", { name: selected })).toHaveAttribute("aria-current", "page");
  });

  it("keeps the evidence link under Documentos", () => {
    pathname = `${BASE}/documents`;
    render(<ProjectSectionTabs projectId="proj_demo_001" />);
    expect(screen.getByRole("link", { name: "Evidencia" })).toHaveAttribute("href", `${BASE}/evidence`);
  });

  it("keeps the original phase-two gate under Resumen", () => {
    const { rerender } = render(<ProjectSectionTabs projectId="proj_demo_001" />);
    expect(screen.queryByRole("link", { name: "Partes interesadas" })).not.toBeInTheDocument();
    mockEnv.FEATURE_PHASE2_MODULES = true;
    rerender(<ProjectSectionTabs projectId="proj_demo_001" />);
    expect(screen.getByRole("link", { name: "Partes interesadas" })).toHaveAttribute("href", `${BASE}/stakeholders`);
  });
});
