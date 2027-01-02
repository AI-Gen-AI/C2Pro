/**
 * Test Suite ID: JAN-FS-04 (antes S3-11)
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 *
 * Lo que tiene que poder hacer un comprador en su primera pantalla, sin descartar nada:
 * crear su proyecto con sus tres documentos, o ver el producto con un proyecto de ejemplo.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import { OnboardingEntry } from "@/components/features/onboarding/OnboardingEntry";

describe("JAN-FS-04 - primera pantalla del comprador", () => {
  it("[JAN-FS-04-UNIT-01] ofrece crear el proyecto propio y los tres documentos que hacen falta", () => {
    render(<OnboardingEntry onStartSampleProject={() => {}} onCreateProject={() => {}} />);

    expect(screen.getByRole("heading", { name: /empieza con tu proyecto/i })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /crear mi proyecto/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("list", { name: /lo que necesitas/i })).toHaveTextContent(/contrato/i);
    expect(screen.getByRole("list", { name: /lo que necesitas/i })).toHaveTextContent(/cronograma/i);
    expect(screen.getByRole("list", { name: /lo que necesitas/i })).toHaveTextContent(/presupuesto/i);
  });

  it("[JAN-FS-04-UNIT-02] crear mi proyecto es una acción, no un adorno: avisa a quien lo monta", () => {
    const onCreateProject = vi.fn();
    render(
      <OnboardingEntry onStartSampleProject={() => {}} onCreateProject={onCreateProject} />,
    );

    fireEvent.click(screen.getByTestId("first-session-create-project"));

    expect(onCreateProject).toHaveBeenCalledTimes(1);
  });

  it("[JAN-FS-04-UNIT-03] el proyecto de ejemplo sigue disponible y dice que no es un proyecto de cliente", () => {
    const onStart = vi.fn();
    render(<OnboardingEntry onStartSampleProject={onStart} onCreateProject={() => {}} />);

    const sample = screen.getByRole("button", { name: /ver un proyecto de ejemplo/i });
    expect(screen.getByRole("status")).toHaveTextContent(/no crea un proyecto de cliente/i);

    sample.focus();
    fireEvent.keyDown(sample, { key: "Enter" });
    expect(onStart).toHaveBeenCalled();
  });

  it("[JAN-FS-04-UNIT-04] sin camino propio no inventa el botón", () => {
    render(<OnboardingEntry onStartSampleProject={() => {}} />);

    expect(screen.queryByTestId("first-session-create-project")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /ver un proyecto de ejemplo/i }),
    ).toBeInTheDocument();
  });

  it("[JAN-FS-04-UNIT-05] un fallo del ejemplo se explica y se puede reintentar", () => {
    render(
      <OnboardingEntry
        onStartSampleProject={() => {}}
        onCreateProject={() => {}}
        initialState="failed"
        errorMessage="El aprovisionamiento ha tardado demasiado"
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(/el aprovisionamiento ha tardado demasiado/i);
    expect(screen.getByRole("button", { name: /reintentar/i })).toBeInTheDocument();
    // El fallo del ejemplo no puede tapar el camino del comprador.
    expect(screen.getByTestId("first-session-create-project")).toBeInTheDocument();
    // Y no se ofrecen dos botones para lo mismo: el del ejemplo deja su sitio al reintento.
    expect(screen.queryByTestId("first-session-sample-project")).not.toBeInTheDocument();
  });
});
