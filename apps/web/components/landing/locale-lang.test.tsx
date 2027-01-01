/**
 * Test Suite ID: TASK-FRT-202
 * Backlog Task: TASK-FRT-202
 */
import { describe, expect, it } from "vitest";
import { render } from "@/src/tests/test-utils";
import { LocaleLang } from "./locale-lang";

describe("LocaleLang", () => {
  it("declara el idioma de la página mientras está montado", () => {
    document.documentElement.lang = "es";
    const { unmount } = render(<LocaleLang locale="en" />);

    expect(document.documentElement.lang).toBe("en");
    unmount();
  });

  it("devuelve el documento al idioma anterior al desmontarse, que es el de la app en español", () => {
    // Caso del HOLD: /en hidrata con lang="en" y el usuario pulsa el acceso a /login en la misma
    // app. El layout raíz persiste, LocaleLang se desmonta, y la interfaz española no debe heredar en.
    document.documentElement.lang = "es";
    const { unmount } = render(<LocaleLang locale="en" />);
    expect(document.documentElement.lang).toBe("en");

    unmount();

    expect(document.documentElement.lang).toBe("es");
  });

  it("no deja el documento sin idioma si no había ninguno declarado", () => {
    document.documentElement.lang = "";
    const { unmount } = render(<LocaleLang locale="en" />);

    unmount();

    expect(document.documentElement.lang).toBe("es");
  });
});
