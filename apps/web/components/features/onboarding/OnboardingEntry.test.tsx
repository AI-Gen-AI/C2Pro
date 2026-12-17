/**
 * Test Suite ID: S3-11
 * Roadmap Reference: S3-11 Onboarding sample project frontend
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import { OnboardingEntry } from "@/components/features/onboarding/OnboardingEntry";

describe("S3-11 RED - OnboardingEntry", () => {
  it("[S3-11-RED-UNIT-01] renders sample project CTA and checklist", () => {
    render(<OnboardingEntry onStartSampleProject={() => {}} />);

    expect(
      screen.getByRole("button", { name: /empezar con un proyecto de ejemplo/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("list", { name: /lista de pasos/i })).toBeInTheDocument();
    expect(
      screen.getByText(/espacio de ejemplo, sin datos reales/i),
    ).toBeInTheDocument();
  });

  it("[S3-11-RED-UNIT-03] shows actionable timeout error with retry", () => {
    render(
      <OnboardingEntry
        onStartSampleProject={() => {}}
        initialState="failed"
        errorMessage="El aprovisionamiento ha tardado demasiado"
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(/el aprovisionamiento ha tardado demasiado/i);
    expect(
      screen.getByRole("button", { name: /reintentar/i }),
    ).toBeInTheDocument();
  });

  it("[S3-11-RED-UNIT-05] exposes accessible headings/list/live status and keyboard activation", () => {
    const onStart = vi.fn();
    render(<OnboardingEntry onStartSampleProject={onStart} />);

    expect(screen.getByRole("heading", { name: /empieza en un minuto/i })).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeInTheDocument();

    const cta = screen.getByRole("button", { name: /empezar con un proyecto de ejemplo/i });
    cta.focus();
    fireEvent.keyDown(cta, { key: "Enter" });
    expect(onStart).toHaveBeenCalled();
  });
});
