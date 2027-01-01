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

  it("al navegar de /en a / y al acceso, el idioma sigue a la ruta y no se queda en inglés", () => {
    // Render inicial: el layout raíz sirve es. Después, la misma instancia recibe el idioma de cada
    // ruta, que es lo que ocurre en una navegación de cliente sin recargar.
    document.documentElement.lang = "es";
    const { rerender } = render(<LocaleLang locale="en" />); // /en
    expect(document.documentElement.lang).toBe("en");

    rerender(<LocaleLang locale="es" />); // / (portada en español)
    expect(document.documentElement.lang).toBe("es");

    rerender(<LocaleLang locale="es" />); // acceso
    expect(document.documentElement.lang).toBe("es");
  });

  it("y de vuelta: del acceso a /en vuelve a declarar inglés", () => {
    document.documentElement.lang = "es";
    const { rerender } = render(<LocaleLang locale="es" />); // acceso
    expect(document.documentElement.lang).toBe("es");

    rerender(<LocaleLang locale="en" />); // /en
    expect(document.documentElement.lang).toBe("en");

    rerender(<LocaleLang locale="es" />); // /
    expect(document.documentElement.lang).toBe("es");
  });
});
