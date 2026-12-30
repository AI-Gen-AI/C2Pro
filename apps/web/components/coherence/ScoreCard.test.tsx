import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { ScoreCard } from "@/components/coherence/ScoreCard";

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/proj_demo_001/coherence",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

vi.mock("@/lib/api/generated", () => ({}));

// Mock useCountUp to return target value immediately (no animation in tests)
vi.mock("@/hooks/useCountUp", () => ({
  useCountUp: (target: number) => target,
}));

describe("ScoreCard", () => {
  it("shows category, score, alerts, and weight", () => {
    renderWithProviders(
      <ScoreCard
        category="SCOPE"
        score={80}
        weight={0.2}
        alertCount={2}
      />,
    );

    // components/ version renders Card with role="button" and aria-label containing category label
    // CATEGORY_CONFIG["SCOPE"] → label: "Alcance", score 80 → severity "Bien"
    expect(
      screen.getByRole("button", { name: /alcance/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("80")).toBeInTheDocument();
    expect(screen.getByText("Alcance")).toBeInTheDocument();
    expect(screen.getByText("20%")).toBeInTheDocument();
  });

  it("never shows 0/100 or English for an unknown score: «Sin datos»", () => {
    const { container } = renderWithProviders(<ScoreCard category="BUDGET" score={null} weight={0.2} alertCount={null} />);
    expect(screen.getByText("Presupuesto")).toBeInTheDocument();
    expect(screen.getAllByText(/sin datos/i).length).toBeGreaterThan(0);
    expect(container.textContent).not.toMatch(/0\/100|Pending|Critical|Budget/);
  });

  it("translates the severity chip", () => {
    renderWithProviders(<ScoreCard category="TIME" score={30} weight={0.2} alertCount={1} />);
    expect(screen.getByText("Crítico")).toBeInTheDocument();
    expect(screen.getByText("Plazo")).toBeInTheDocument();
  });

  it("renders a category with no evidence (score 0 placeholder) as «Sin datos suficientes», never as Crítico", () => {
    const { container } = renderWithProviders(<ScoreCard category="SCOPE" score={0} weight={0.2} alertCount={0} />);
    expect(screen.getByText("Sin datos suficientes")).toBeInTheDocument();
    expect(screen.queryByText("Crítico")).not.toBeInTheDocument();
    expect(container.textContent).not.toMatch(/0\/100/);
    expect(screen.getByRole("button", { name: /sin datos suficientes/i })).toBeInTheDocument();
  });

  it("keeps a real low score as Crítico", () => {
    renderWithProviders(<ScoreCard category="SCOPE" score={5} weight={0.2} alertCount={1} />);
    expect(screen.getByText("Crítico")).toBeInTheDocument();
  });
});
