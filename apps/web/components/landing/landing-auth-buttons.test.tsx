/**
 * Test Suite ID: TASK-FRT-198
 * Backlog Task: TASK-FRT-198
 */
import { describe, expect, it } from "vitest";
import { render, screen } from "@/src/tests/test-utils";

import { LandingAuthButtons } from "./landing-auth-buttons";

describe("LandingAuthButtons", () => {
  it("shows the sign-in action without asking Clerk", () => {
    render(<LandingAuthButtons />);

    expect(
      screen.getByRole("link", { name: "Iniciar sesión" }),
    ).toHaveAttribute("href", "/login");
    expect(
      screen.getByRole("link", { name: "Unirse al piloto" }),
    ).toHaveAttribute("href", "#waitlist");
    expect(
      screen.queryByRole("link", { name: "Ir al workspace" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the workspace out of the landing: /login decides with the session", () => {
    render(<LandingAuthButtons />);

    expect(
      screen.queryByRole("link", { name: "Ir al workspace" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Iniciar sesión" })).toHaveAttribute(
      "href",
      "/login",
    );
  });

  it("uses provided labels for locale-specific copy", () => {
    render(
      <LandingAuthButtons
        labels={{
          signIn: "Sign in",
          joinPilot: "Join the pilot",
          workspace: "Go to workspace",
        }}
      />,
    );

    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(
      screen.getByRole("link", { name: "Join the pilot" }),
    ).toHaveAttribute("href", "#waitlist");
  });
});
