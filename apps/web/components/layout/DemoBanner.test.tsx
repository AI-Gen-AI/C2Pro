import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { DemoBanner } from "./DemoBanner";

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

vi.mock("@/lib/api/generated", () => ({}));

describe("DemoBanner", () => {
  it("renders demo status messaging with the provided project name", () => {
    renderWithProviders(<DemoBanner projectName="Atlas Plaza" />);

    expect(
      screen.getByRole("status", { name: /aviso del modo de demostración/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/espacio de demostración/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/proyecto de demostración atlas plaza, no el espacio de trabajo de un cliente/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/sin subidas reales/i),
    ).toBeInTheDocument();
  });

  it("fires the dismiss callback when clicked", async () => {
    const user = userEvent.setup();
    const onDismiss = vi.fn();
    renderWithProviders(<DemoBanner onDismiss={onDismiss} />);

    await user.click(
      screen.getByRole("button", { name: /cerrar el aviso de demostración/i }),
    );

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
