import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@clerk/nextjs", () => ({
  ClerkProvider: ({ children }: { children: ReactNode }) => (
    <div data-testid="clerk-provider">{children}</div>
  ),
}));

vi.mock("@/components/providers/AuthSync", () => ({
  AuthSync: ({ children }: { children: ReactNode }) => (
    <div data-testid="auth-sync">{children}</div>
  ),
}));

vi.mock("@/contexts/AuthContext", () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => (
    <div data-testid="auth-provider">{children}</div>
  ),
}));

vi.mock("@/contexts/demo-mode", () => ({
  DemoModeProvider: ({ children }: { children: ReactNode }) => (
    <div data-testid="demo-mode">{children}</div>
  ),
}));

import { ClerkShell } from "./ClerkShell";

describe("ClerkShell", () => {
  it("envuelve a los hijos con sesión, inquilino y modo demo", () => {
    render(
      <ClerkShell>
        <p>Contenido de la app</p>
      </ClerkShell>,
    );

    expect(screen.getByTestId("clerk-provider")).toBeInTheDocument();
    expect(screen.getByTestId("auth-sync")).toBeInTheDocument();
    expect(screen.getByTestId("auth-provider")).toBeInTheDocument();
    expect(screen.getByTestId("demo-mode")).toBeInTheDocument();
    expect(screen.getByText("Contenido de la app")).toBeInTheDocument();
  });
});
