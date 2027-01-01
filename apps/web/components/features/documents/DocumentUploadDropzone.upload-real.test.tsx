/**
 * Test Suite ID: S2-09
 * La subida real, sin sustituir el módulo de la API: lo que se intercepta es la red.
 *
 * El resto de pruebas de esta carpeta cambian `@/lib/api` por un doble, así que no ven el camino
 * que recorre un error de verdad (estado incierto, código del servidor). Aquí se usa el
 * `uploadDocument` real y se responde con MSW.
 */
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentUploadDropzone } from "@/components/features/documents/DocumentUploadDropzone";
import { http, HttpResponse } from "@/src/tests/shims/msw";
import { setupServer } from "@/src/tests/shims/msw-node";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ getToken: async () => "fresh-token-123" }),
}));

const server = setupServer(
  http.get("/api/runtime/backend-url", () =>
    HttpResponse.json({ apiBaseUrl: "https://api.test/api/v1" }),
  ),
);

function createFile(name: string, type: string, size = 1024): File {
  return new File([new Uint8Array(size)], name, { type });
}

async function subir(projectId: string): Promise<void> {
  render(<DocumentUploadDropzone projectId={projectId} />);
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [createFile("contract.pdf", "application/pdf")] } });
  fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));
}

describe("S2-09 - la subida real con la red interceptada", () => {
  beforeEach(() => {
    server.listen({ onUnhandledRequest: "bypass" });
  });

  afterEach(() => {
    server.close();
  });

  it("una respuesta perdida se cuenta como estado incierto, no como fallo del servidor", async () => {
    server.use(
      http.post("/api/v1/projects/proj_real_001/documents", () => {
        throw new TypeError("Failed to fetch");
      }),
    );

    await subir("proj_real_001");

    // El texto es el del módulo real: no se sabe si el archivo llegó, y se invita a mirar la lista
    // antes de repetir, que es lo que evita duplicar el documento.
    expect(
      await screen.findByText(/no sabemos si la subida llegó: el servidor no respondió/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/no se pudo completar la subida en este momento/i)).toBeNull();
  });

  it("un 409 del servidor se explica con su código y no como respuesta perdida", async () => {
    server.use(
      http.post("/api/v1/projects/proj_real_002/documents", () =>
        HttpResponse.json({ detail: "La subida falló con el código 409." }, { status: 409 }),
      ),
    );

    await subir("proj_real_002");

    // El mensaje real acaba en punto: el código se lee igual y la interfaz no invita a repetir
    // a ciegas, sino a contactar con soporte si persiste.
    expect(
      await screen.findByText(/el servidor devolvió el código 409 antes de poder poner el archivo en cola/i),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/no sabemos si la subida llegó/i),
    ).toBeNull();
  });
});
