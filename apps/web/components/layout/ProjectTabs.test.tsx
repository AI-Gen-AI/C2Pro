import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { ProjectTabs } from "./ProjectTabs";

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/proj_demo_001",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

vi.mock("@/lib/api/generated", () => ({}));

// The phase-2 gate is read from the validated env at render time: make it switchable per test.
const mockEnv = vi.hoisted(() => ({ FEATURE_PHASE2_MODULES: false }));
vi.mock("@/config/env", () => ({ env: mockEnv }));

const BASE = "/projects/proj_demo_001";

describe("ProjectTabs", () => {
  beforeEach(() => {
    mockEnv.FEATURE_PHASE2_MODULES = false;
  });

  it("renders the project tabs in Spanish (incl. report and the canonical WBS) with phase2 modules gated off", () => {
    renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);

    const nav = screen.getByRole("navigation", { name: /pestañas del proyecto/i });
    const links = screen.getAllByRole("link");

    expect(nav).toBeInTheDocument();
    // 13 defined tabs minus the one phase2 tab (Partes interesadas) gated off by default: the canonical WBS is not gated.
    expect(links).toHaveLength(12);
    expect(screen.getByRole("link", { name: "Resumen" })).toHaveAttribute("href", BASE);
    expect(screen.getByRole("link", { name: "Coherencia" })).toHaveAttribute("href", `${BASE}/coherence`);
    expect(screen.getByRole("link", { name: "Documentos" })).toHaveAttribute("href", `${BASE}/documents`);
    expect(screen.getByRole("link", { name: "Evidencia" })).toHaveAttribute("href", `${BASE}/evidence`);
    expect(screen.getByRole("link", { name: "¿Qué cambió?" })).toHaveAttribute("href", `${BASE}/changes`);
    expect(screen.getByRole("link", { name: "Alertas" })).toHaveAttribute("href", `${BASE}/alerts`);
    expect(screen.getByRole("link", { name: "Revisión" })).toHaveAttribute("href", `${BASE}/review`);
    expect(screen.getByRole("link", { name: "Desglose (WBS)" })).toHaveAttribute("href", `${BASE}/wbs`);
    expect(screen.getByRole("link", { name: "Salud del proyecto" })).toHaveAttribute("href", `${BASE}/analysis`);
    expect(screen.getByRole("link", { name: "Presupuesto" })).toHaveAttribute("href", `${BASE}/budget`);
    expect(screen.getByRole("link", { name: "Informe" })).toHaveAttribute("href", `${BASE}/report`);
    expect(screen.getByRole("link", { name: "Ajustes" })).toHaveAttribute("href", `${BASE}/settings`);
    expect(screen.queryByRole("link", { name: /partes interesadas/i })).not.toBeInTheDocument();
  });

  it("keeps ¿Qué cambió? visible whether or not the deferred phase-2 modules are enabled", () => {
    const { unmount } = renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);
    expect(screen.getByRole("link", { name: "¿Qué cambió?" })).toHaveAttribute("href", `${BASE}/changes`);
    unmount();

    mockEnv.FEATURE_PHASE2_MODULES = true;
    renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);
    expect(screen.getByRole("link", { name: "¿Qué cambió?" })).toHaveAttribute("href", `${BASE}/changes`);
  });

  it("defers only stakeholders (and never procurement or RACI tabs) while phase 2 is off", () => {
    renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);

    expect(screen.queryByRole("link", { name: /partes interesadas/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /compras|procurement|raci/i })).not.toBeInTheDocument();
    const hrefs = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
    expect(hrefs.some((href) => /stakeholders|procurement|raci/.test(href ?? ""))).toBe(false);
  });

  it("shows the stakeholders tab only when phase 2 is enabled", () => {
    mockEnv.FEATURE_PHASE2_MODULES = true;
    renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);

    expect(screen.getByRole("link", { name: "Partes interesadas" })).toHaveAttribute("href", `${BASE}/stakeholders`);
    expect(screen.getAllByRole("link")).toHaveLength(13);
  });

  it("sets aria-current='page' on the active tab", () => {
    renderWithProviders(<ProjectTabs projectId="proj_demo_001" />);

    const overviewTab = screen.getByRole("link", { name: "Resumen" });
    expect(overviewTab).toHaveAttribute("aria-current", "page");

    const coherenceTab = screen.getByRole("link", { name: "Coherencia" });
    expect(coherenceTab).not.toHaveAttribute("aria-current");
  });
});
