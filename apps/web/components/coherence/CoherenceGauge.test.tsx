import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { CoherenceGauge } from "@/components/coherence/CoherenceGauge";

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

// Mock recharts to render simple DOM elements
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  RadialBarChart: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  RadialBar: () => <div />,
}));

describe("CoherenceGauge", () => {
  it("renders an accessible gauge with score metadata", () => {
    renderWithProviders(
      <CoherenceGauge
        score={82}
        documentsAnalyzed={8}
        dataPointsChecked={2847}
      />,
    );

    // components/ version auto-generates label via getScoreLabel(82) = "Good"
    expect(
      screen.getByRole("img", { name: /índice de coherencia: 82\/100/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("82")).toBeInTheDocument();
    expect(
      screen.getByText((content, element) => {
        if (!element) return false;
        return (
          content.includes("Calculado sobre") &&
          (element.textContent?.includes("8") ?? false) &&
          (element.textContent?.includes("documentos") ?? false)
        );
      }),
    ).toBeInTheDocument();
  });

  it("shows «Índice parcial · calculado con N de 6 áreas» instead of «Bien» when areas lack evidence", () => {
    renderWithProviders(
      <CoherenceGauge score={75} documentsAnalyzed={3} dataPointsChecked={3} partial={{ covered: 3, total: 6 }} />,
    );
    expect(screen.getByText("Índice parcial · calculado con 3 de 6 áreas")).toBeInTheDocument();
    expect(screen.queryByText("Bien")).not.toBeInTheDocument();
  });

  it("keeps the verdict when every area has evidence", () => {
    renderWithProviders(
      <CoherenceGauge score={75} documentsAnalyzed={3} dataPointsChecked={3} partial={{ covered: 6, total: 6 }} />,
    );
    expect(screen.getByText("Bien")).toBeInTheDocument();
  });
});
