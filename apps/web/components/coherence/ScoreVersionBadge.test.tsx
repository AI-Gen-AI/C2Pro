import { describe, expect, it } from "vitest";
import userEvent from "@testing-library/user-event";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { ScoreVersionBadge } from "@/components/coherence/ScoreVersionBadge";

describe("ScoreVersionBadge", () => {
  it("renders v1 label for canonical coherence-v1 score", () => {
    renderWithProviders(<ScoreVersionBadge scoreVersion="coherence-v1" />);

    expect(screen.getByText("(v1)")).toBeInTheDocument();
    expect(screen.getByLabelText(/índice de coherencia v1/i)).toBeInTheDocument();
  });

  it("renders v2 label for canonical coherence-v2 score", () => {
    renderWithProviders(<ScoreVersionBadge scoreVersion="coherence-v2" />);

    expect(screen.getByText("(v2)")).toBeInTheDocument();
    expect(screen.getByLabelText(/índice de coherencia v2 basado en evidencia/i)).toBeInTheDocument();
  });

  it("gracefully renders legacy v0_flag_based as v1 until DB migration", () => {
    // Phase F: legacy values backfill to coherence-v1 in the DB migration.
    // Until deployment finishes, the badge renders unknown legacy values as (v1).
    renderWithProviders(<ScoreVersionBadge scoreVersion="v0_flag_based" />);

    expect(screen.getByText("(v1)")).toBeInTheDocument();
    expect(screen.getByLabelText(/índice de coherencia v1/i)).toBeInTheDocument();
  });

  it("gracefully renders legacy v1_exponential_decay as v1 until DB migration", () => {
    renderWithProviders(<ScoreVersionBadge scoreVersion="v1_exponential_decay" />);

    expect(screen.getByText("(v1)")).toBeInTheDocument();
    expect(screen.getByLabelText(/índice de coherencia v1/i)).toBeInTheDocument();
  });

  it("shows customer-facing version guidance without a dead internal FAQ link", async () => {
    renderWithProviders(<ScoreVersionBadge scoreVersion="coherence-v1" />);

    // El tooltip ya no está siempre montado (tapaba el aviso del índice), así
    // que se abre como lo abriría una persona: puntero y, si el entorno no
    // emite eventos de puntero, foco.
    const trigger = screen.getByLabelText(/índice de coherencia v1/i);
    await userEvent.setup().hover(trigger);
    trigger.focus();

    // The useful tooltip guidance copy is preserved...
    expect(
      (await screen.findAllByText(/La versión 1 pondera la gravedad/i))[0],
    ).toBeInTheDocument();

    // ...but the previously-hardcoded internal route (a production 404 — Coherence is demoted,
    // so no V1 doc is served) must never return to the component.
    expect(screen.queryByRole("link", { name: /what changed/i })).not.toBeInTheDocument();
    expect(
      document.querySelector('a[href="/docs/customer/COHERENCE_V1_FAQ.md"]'),
    ).toBeNull();
  });

  it("data-score-version attribute reflects canonical resolved version", () => {
    renderWithProviders(<ScoreVersionBadge scoreVersion="v1_exponential_decay" />);
    const button = screen.getByRole("button");
    expect(button).toHaveAttribute("data-score-version", "coherence-v1");
  });
});
