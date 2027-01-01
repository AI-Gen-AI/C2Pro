import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { useSidebarStore } from "@/stores/sidebar";
import { AppSidebar } from "./AppSidebar";

const mockEnv = {
  APP_MODE: "production" as const,
  API_BASE_URL: "/api",
  BACKEND_ORIGIN: "",
  COHERENCE_BASE_URL: "/coherence",
  IS_DEMO: false,
  IS_DEV: false,
  FEATURE_INTERNAL_DASHBOARDS: false,
  FEATURE_PHASE2_MODULES: false,
  FEATURE_RACI_GENERATION: false,
  SENTRY_DSN: undefined,
};

vi.mock("@/config/env", () => ({
  get env() {
    return mockEnv;
  },
}));

const pathnameState = { value: "/projects" };
const organizationState = {
  value: {
    organization: {
      name: "Atlas Ridge",
    },
  },
};

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useOrganization: () => organizationState.value,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => pathnameState.value,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

vi.mock("@/lib/api/generated", () => ({}));

describe("AppSidebar", () => {
  beforeEach(() => {
    useSidebarStore.setState({ isCollapsed: false, width: 240 });
    mockEnv.FEATURE_INTERNAL_DASHBOARDS = false;
    mockEnv.FEATURE_PHASE2_MODULES = false;
    mockEnv.FEATURE_RACI_GENERATION = false;
  });

  it("renders primary navigation with active link state", () => {
    pathnameState.value = "/projects";
    renderWithProviders(<AppSidebar />);

    const nav = screen.getByRole("navigation", { name: /navegación principal/i });
    expect(nav).toBeInTheDocument();

    const activeLink = screen.getByRole("link", { name: /proyectos/i });
    expect(activeLink).toHaveAttribute("aria-current", "page");
  });

  it("toggles collapsed state via the control button", async () => {
    pathnameState.value = "/projects";
    const user = userEvent.setup();
    renderWithProviders(<AppSidebar />);

    const collapseButton = screen.getByRole("button", {
      name: /contraer barra lateral/i,
    });
    expect(collapseButton).toHaveAttribute("aria-expanded", "true");
    expect(collapseButton).toHaveAttribute("aria-controls", "primary-navigation");
    await user.click(collapseButton);

    const expandButton = screen.getByRole("button", { name: /expandir barra lateral/i });
    expect(expandButton).toBeInTheDocument();
    expect(expandButton).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("complementary", { name: /barra lateral de la aplicación/i })).toBeInTheDocument();
  });

  it("keeps real workspace navigation out of the /demo route space", () => {
    pathnameState.value = "/projects";
    renderWithProviders(<AppSidebar />);

    expect(screen.getByText("Atlas Ridge")).toBeInTheDocument();
    expect(screen.queryByText(/torre skyline/i)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /proyectos/i })).toHaveAttribute(
      "href",
      "/projects",
    );
    expect(screen.getByRole("link", { name: /ajustes/i })).toHaveAttribute(
      "href",
      "/settings",
    );
  });

  it("marks demo route context as sample data only", () => {
    pathnameState.value = "/demo/projects";
    renderWithProviders(<AppSidebar />);

    expect(screen.getByText(/espacio de demostración/i)).toBeInTheDocument();
    expect(screen.getByText(/solo datos de ejemplo/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /proyectos/i })).toHaveAttribute(
      "href",
      "/demo/projects",
    );
  });

  it("routes the dashboard nav item to the authenticated home", () => {
    pathnameState.value = "/dashboard";
    renderWithProviders(<AppSidebar />);

    expect(screen.getByRole("link", { name: /panel/i })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(screen.getByRole("link", { name: /panel/i })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("keeps the dashboard nav item inactive on the public landing root", () => {
    pathnameState.value = "/";
    renderWithProviders(<AppSidebar />);

    expect(screen.getByRole("link", { name: /panel/i })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(screen.getByRole("link", { name: /panel/i })).not.toHaveAttribute("aria-current");
  });

  it("keeps the active projects item readable against the sidebar accent background", () => {
    pathnameState.value = "/projects";
    renderWithProviders(<AppSidebar />);

    expect(screen.getByRole("link", { name: /proyectos/i })).not.toHaveClass(
      "text-white",
    );
  });

  it("does not show a legacy alerts badge in the real workspace when no live count is wired", () => {
    pathnameState.value = "/projects";
    renderWithProviders(<AppSidebar />);

    expect(screen.queryByText(/^7$/)).not.toBeInTheDocument();
  });

  it("prunes stakeholders, ai-analytics and observability sidebar links when feature flags are off", () => {
    pathnameState.value = "/projects";
    mockEnv.FEATURE_INTERNAL_DASHBOARDS = false;
    mockEnv.FEATURE_PHASE2_MODULES = false;
    renderWithProviders(<AppSidebar />);

    expect(screen.queryByRole("link", { name: /partes interesadas/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /ai.analytics/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /observability/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^evidencia$/i })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /panel/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /proyectos/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /alertas/i })).toBeInTheDocument();
  });

  it("shows the stakeholders sidebar link when FEATURE_PHASE2_MODULES is on, and never a global evidence link", () => {
    pathnameState.value = "/projects";
    mockEnv.FEATURE_PHASE2_MODULES = true;
    renderWithProviders(<AppSidebar />);

    expect(screen.getByRole("link", { name: /partes interesadas/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^evidencia$/i })).not.toBeInTheDocument();
  });

  it("shows ai-analytics sidebar link when FEATURE_INTERNAL_DASHBOARDS is on", () => {
    pathnameState.value = "/projects";
    mockEnv.FEATURE_INTERNAL_DASHBOARDS = true;
    renderWithProviders(<AppSidebar />);

    expect(screen.getByRole("link", { name: /analítica de ia/i })).toBeInTheDocument();
  });
});
