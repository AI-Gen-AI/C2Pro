/**
 * La subida, a nivel de RED: se monta la pantalla real y se deja correr el `uploadDocument` de
 * verdad contra un `fetch` interceptado. No se simula el módulo de la API, así que la prueba
 * distingue de verdad los dos caminos (subida directa al backend y reintento por el proxy del
 * mismo origen) y falla si el arreglo desaparece.
 *
 * El caso es el del piloto: la subida directa al backend no deja leer la respuesta (CORS) y el
 * documento sí queda guardado.
 */
import { fireEvent, render, screen, waitFor } from "@/src/tests/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentUploadDropzone } from "@/components/features/documents/DocumentUploadDropzone";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ getToken: () => Promise.resolve("token-de-prueba") }),
}));

const PROJECT_ID = "proj_red_001";
const BACKEND = "https://backend.example/api/v1";

function createFile(name: string, type: string, size = 1024): File {
  return new File([new Uint8Array(size)], name, { type });
}

type Call = { url: string; method: string; authorization: string | null };

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

function stubNetwork(options: {
  /** El registro del proyecto responde; si es false, deja de responder (estado desconocido). */
  registerReadable: boolean;
  /** Documento que aparece en el registro DESPUÉS de la subida. */
  savedDocument?: { id: string; filename: string; document_type: string; file_size_bytes: number };
  /** El reintento por el proxy también se pierde. */
  proxyFails?: boolean;
}) {
  const calls: Call[] = [];
  let uploaded = false;

  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = (init?.headers ?? {}) as Record<string, string>;
    calls.push({ url, method, authorization: headers.Authorization ?? null });

    if (url.includes("/api/runtime/backend-url")) {
      return Promise.resolve(json(200, { apiBaseUrl: BACKEND }));
    }

    if (method === "GET" && url.includes("/documents?skip=")) {
      if (!options.registerReadable) {
        return Promise.resolve(json(503, { detail: "no disponible" }));
      }
      const items =
        uploaded && options.savedDocument ? [options.savedDocument] : [];
      return Promise.resolve(json(200, { items, total_count: items.length }));
    }

    if (method === "POST" && url.startsWith(BACKEND)) {
      // El backend guarda el documento y el navegador no puede leer la respuesta (CORS).
      uploaded = true;
      return Promise.reject(new TypeError("Failed to fetch"));
    }

    if (method === "POST" && url.startsWith("/api/projects/")) {
      if (options.proxyFails) {
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve(
        json(202, { id: options.savedDocument?.id ?? "doc-proxy", task_id: "task-proxy" }),
      );
    }

    return Promise.resolve(json(404, { detail: "no encontrado" }));
  });

  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

async function uploadThroughUi(onUploadComplete = vi.fn()): Promise<void> {
  render(<DocumentUploadDropzone projectId={PROJECT_ID} onUploadComplete={onUploadComplete} />);

  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [createFile("contrato.pdf", "application/pdf")] } });
  fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));
}

describe("subida de documentos a nivel de red", () => {
  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("da la subida por aceptada cuando el servidor guardó el documento pese al CORS", { timeout: 40_000 }, async () => {
    const calls = stubNetwork({
      registerReadable: true,
      savedDocument: {
        id: "doc-guardado",
        filename: "contrato.pdf",
        document_type: "contract",
        file_size_bytes: 1024,
      },
    });
    const onUploadComplete = vi.fn();

    await uploadThroughUi(onUploadComplete);

    expect(
      await screen.findByText(/subida aceptada para 1 archivo/i, {}, { timeout: 20_000 }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/failed to fetch/i)).not.toBeInTheDocument();
    await waitFor(() => expect(onUploadComplete).toHaveBeenCalledTimes(1));

    // Se subió al backend y se preguntó al registro: ni un POST de más (no hay duplicado).
    const posts = calls.filter((call) => call.method === "POST" && !call.url.includes("backend-url"));
    expect(posts).toHaveLength(1);
  });

  it("reintenta por el proxy del mismo origen cuando el documento no está en el registro", { timeout: 40_000 }, async () => {
    const calls = stubNetwork({ registerReadable: true });

    await uploadThroughUi();

    expect(
      await screen.findByText(/subida aceptada para 1 archivo/i, {}, { timeout: 20_000 }),
    ).toBeInTheDocument();
    const posts = calls.filter((call) => call.method === "POST" && !call.url.includes("backend-url"));
    expect(posts.map((call) => call.url)).toEqual([
      `${BACKEND}/projects/${PROJECT_ID}/documents`,
      `/api/projects/${PROJECT_ID}/documents`,
    ]);
  });

  it("no reintenta y avisa de estado desconocido cuando no puede leer el registro", { timeout: 40_000 }, async () => {
    const calls = stubNetwork({ registerReadable: false });

    await uploadThroughUi();

    expect(
      await screen.findByText(/no sabemos si la subida llegó/i, {}, { timeout: 20_000 }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/failed to fetch/i)).not.toBeInTheDocument();
    const posts = calls.filter((call) => call.method === "POST" && !call.url.includes("backend-url"));
    // Un único POST: reintentar sin poder comprobar duplicaría el documento.
    expect(posts).toHaveLength(1);
  });

  it("informa del fallo en español cuando también se pierde el reintento por el proxy", { timeout: 40_000 }, async () => {
    stubNetwork({ registerReadable: true, proxyFails: true });

    await uploadThroughUi();

    expect(
      await screen.findByText(/no se pudo completar la subida/i, {}, { timeout: 20_000 }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/failed to fetch/i)).not.toBeInTheDocument();
  });
});
