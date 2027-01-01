import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import { RequestError } from "./RequestError";

describe("RequestError", () => {
  it("shows the Spanish timeout message with a retry action", () => {
    const onRetry = vi.fn();
    render(
      <RequestError
        error={Object.assign(new Error("x"), { code: "ECONNABORTED" })}
        fallback="No se pudo cargar el listado"
        onRetry={onRetry}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(
      "El servidor tarda en responder; inténtalo de nuevo.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("never shows raw English error text and hides the button without a retry handler", () => {
    render(<RequestError error={new Error("Network down")} fallback="No se pudo cargar el listado" />);

    expect(screen.queryByText(/network down/i)).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/no se pudo cargar el listado/i);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
