import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { uploadDocument as uploadDocumentType } from "./index";

const fetchMock = vi.fn();
const mockedHandleAuthErrorStatus = vi.fn();
const mockedStore = vi.hoisted(() => ({
  getState: vi.fn().mockReturnValue({
    token: "token-123",
    tenantId: "tenant-001",
  }),
}));

vi.mock("./client", () => ({
  apiClient: {
    defaults: {},
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
  handleAuthErrorStatus: (...args: unknown[]) =>
    mockedHandleAuthErrorStatus(...args),
}));

vi.mock("@/stores/auth", () => ({
  useAuthStore: mockedStore,
}));


/** Mock the `/api/runtime/backend-url` lookup that precedes every upload. */
function mockBackendUrl(apiBaseUrl: string | null): void {
  fetchMock.mockResolvedValueOnce({
    ok: true,
    json: vi.fn().mockResolvedValue({ apiBaseUrl }),
  });
}

/**
 * La foto del registro del proyecto que se toma ANTES de subir. Es lo que permite reconocer,
 * cuando el navegador pierde la respuesta, el documento que creó esa subida y no confundirlo con
 * uno que ya estaba.
 */
function mockDocumentRegisterBeforeUpload(items: unknown[] = []): void {
  fetchMock.mockResolvedValueOnce({
    ok: true,
    json: vi.fn().mockResolvedValue({ items }),
  });
}

describe("uploadDocument", () => {
  beforeEach(() => {
    // CI may inject an absolute preview API URL. Tests of the runtime URL
    // lookup must start from a same-origin base unless explicitly overridden.
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.resetModules();
    fetchMock.mockReset();
    mockedHandleAuthErrorStatus.mockReset();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("uses the absolute UAT API base directly, without a missing same-origin URL lookup", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://c2pro-integrated-uat-api-pilot.up.railway.app/api/v1");
    const { uploadDocument } = await import("./index");
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-uat", task_id: "task-uat" }),
    });
    await uploadDocument("p-uat", new File(["PDF"], "contract.pdf", { type: "application/pdf" }));
    // Foto del registro + subida: la foto no añade ninguna escritura.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledWith(
      "https://c2pro-integrated-uat-api-pilot.up.railway.app/api/v1/projects/p-uat/documents",
      expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
    );
  });

  it("uploads directly to the backend (bypassing the Vercel proxy) when an absolute backend URL is available", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-1", task_id: "task-1" }),
    });

    const file = new File(["contract"], "contract.pdf", {
      type: "application/pdf",
    });

    await uploadDocument("proj_live_001", file, "contract");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/runtime/backend-url",
      expect.objectContaining({ cache: "no-store" }),
    );
    // The document POST must go straight to the backend, NOT the /api proxy,
    // so Vercel's ~4.5MB serverless body limit never applies.
    expect(fetchMock).toHaveBeenCalledWith(
      "https://backend.example/api/v1/projects/proj_live_001/documents",
      expect.objectContaining({
        method: "POST",
        headers: {
          Authorization: "Bearer token-123",
          "X-Tenant-ID": "tenant-001",
        },
        body: expect.any(FormData),
      }),
    );
  });

  it("falls back to the same-origin API proxy when no absolute backend URL is configured", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument } = await import("./index");

    mockBackendUrl(null);
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-1", task_id: "task-1" }),
    });

    const file = new File(["contract"], "contract.pdf", {
      type: "application/pdf",
    });

    await uploadDocument("proj_live_001", file, "contract");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/proj_live_001/documents",
      expect.objectContaining({
        method: "POST",
        headers: {
          Authorization: "Bearer token-123",
          "X-Tenant-ID": "tenant-001",
        },
        body: expect.any(FormData),
      }),
    );
  });

  it("sends the selected generated document type in the multipart body", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-1", task_id: "task-1" }),
    });

    const file = new File(["budget"], "budget.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });

    await uploadDocument("proj_live_001", file, "budget");

    // Call 0 is the backend-url lookup, 1 the register snapshot, 2 the document POST.
    const [, init] = fetchMock.mock.calls[2]!;
    const formData = (init as RequestInit).body as FormData;
    expect(formData.get("document_type")).toBe("budget");
  });

  it("does not accept the removed BOM upload type at compile time", () => {
    const acceptsDocumentType = (
      _value: Parameters<typeof uploadDocumentType>[2],
    ) => undefined;

    // @ts-expect-error BOM is not a generated backend DocumentType.
    acceptsDocumentType(`BO${"M"}`);
    expect(true).toBe(true);
  });

  it("explica en español que el archivo es demasiado grande (413)", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 413,
      json: vi.fn().mockResolvedValue({}),
    });

    const file = new File(["x".repeat(10)], "big.pdf", {
      type: "application/pdf",
    });

    await expect(
      uploadDocument("proj_live_001", file, "contract"),
    ).rejects.toThrow(/demasiado grande/i);
  });

  it("routes 401 upload failures through shared auth handling", async () => {
    const { uploadDocument } = await import("./index");

    // Applies to both the backend-url lookup and the upload POST.
    fetchMock.mockResolvedValue({
      ok: false,
      status: 401,
      json: vi.fn().mockResolvedValue({ detail: "Unauthorized" }),
    });

    const file = new File(["contract"], "contract.pdf", {
      type: "application/pdf",
    });

    await expect(
      uploadDocument("proj_live_001", file, "contract"),
    ).rejects.toThrow("Unauthorized");

    expect(mockedHandleAuthErrorStatus).toHaveBeenCalledWith(401, expect.any(String));
  });

  it("da por aceptada la subida que el servidor sí guardó cuando el navegador pierde la respuesta", async () => {
    // Defecto real del piloto: el backend responde 202 y guarda el documento, pero el navegador
    // se queda sin respuesta («Failed to fetch»). La interfaz decía que la subida había fallado y
    // dejaba el diálogo abierto, así que la persona volvía a subir y creaba un duplicado.
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    mockDocumentRegisterBeforeUpload([]);
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    // El servidor sí lo guardó: el documento aparece en el registro con su nombre y su tamaño.
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({
        items: [
          {
            id: "doc-guardado",
            filename: "contract.pdf",
            document_type: "contract",
            file_size_bytes: 8,
          },
        ],
      }),
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).resolves.toEqual({
      id: "doc-guardado",
      task_id: null,
    });
  });

  it("no da por aceptada una subida que no aparece en el registro del proyecto", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    // Las consultas al registro responden vacío; toda subida se queda sin respuesta, también el
    // reintento por el proxy del mismo origen.
    fetchMock.mockImplementation((url: string) =>
      String(url).includes("/documents?skip=0&limit=100")
        ? Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) })
        : Promise.reject(new TypeError("Failed to fetch")),
    );
    mockDocumentRegisterBeforeUpload([]);

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      /No se pudo completar la subida/,
    );
  }, 15_000);

  it("no confunde un documento anterior con el de esta subida", async () => {
    const { uploadDocument } = await import("./index");

    const previous = {
      id: "doc-anterior",
      filename: "contract.pdf",
      document_type: "contract",
      file_size_bytes: 8,
    };
    mockBackendUrl("https://backend.example/api/v1");
    // El registro sólo contiene el documento que ya estaba antes de subir, y el reintento por el
    // proxy tampoco llega.
    fetchMock.mockImplementation((url: string) =>
      String(url).includes("/documents?skip=0&limit=100")
        ? Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [previous] }) })
        : Promise.reject(new TypeError("Failed to fetch")),
    );
    mockDocumentRegisterBeforeUpload([previous]);

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      /No se pudo completar la subida/,
    );
  }, 15_000);

  it("reintenta por el proxy del mismo origen cuando el backend no deja leer la respuesta por CORS", async () => {
    // Causa raíz del defecto del piloto: la subida directa al backend recibe un 202 sin
    // `Access-Control-Allow-Origin`, el navegador tira la respuesta y el `fetch` se rechaza. El
    // proxy del mismo origen no depende de ese CORS: se reintenta por ahí, y sólo después de
    // comprobar que el servidor no guardó ya el documento.
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument } = await import("./index");

    const seen: string[] = [];
    fetchMock.mockImplementation((url: string) => {
      const target = String(url);
      seen.push(target);
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("/documents?skip=0&limit=100")) {
        return Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) });
      }
      if (target.startsWith("https://backend.example")) {
        // El backend no devuelve nada que el navegador pueda leer: es lo que ve Chromium.
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve({
        ok: true,
        status: 202,
        json: vi.fn().mockResolvedValue({ id: "doc-por-proxy", task_id: "task-proxy" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).resolves.toEqual({
      id: "doc-por-proxy",
      task_id: "task-proxy",
    });
    expect(seen).toContain("/api/projects/proj_live_001/documents");
  }, 15_000);

  it("no reintenta por el proxy un archivo que no cabe en él", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument } = await import("./index");

    const posts: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts.push(target);
      }
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("/documents?skip=0&limit=100")) {
        return Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) });
      }
      return Promise.reject(new TypeError("Failed to fetch"));
    });

    // 5 MB: por encima del tope del proxy, así que reintentar daría 413.
    const big = new File([new Uint8Array(5 * 1024 * 1024)], "grande.pdf", {
      type: "application/pdf",
    });

    await expect(uploadDocument("proj_live_001", big, "contract")).rejects.toThrow(
      /No se pudo completar la subida/,
    );
    expect(posts.some((target) => target.startsWith("/api/projects/"))).toBe(false);
  }, 20_000);

  it("no reintenta si no pudo leer la foto previa del registro: estado desconocido", async () => {
    // Sin foto previa no se puede distinguir el documento de esta subida de uno anterior. Antes se
    // reintentaba igualmente y duplicaba el documento que el servidor ya había guardado.
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    const posts: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts.push(target);
      }
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("/documents?skip=")) {
        // El registro no se puede leer (por ejemplo, también bloqueado).
        return Promise.resolve({ ok: false, status: 503, json: vi.fn().mockResolvedValue({}) });
      }
      return Promise.reject(new TypeError("Failed to fetch"));
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    // Ni un solo POST más: reintentar a ciegas duplicaría el documento.
    expect(posts).toHaveLength(1);
  }, 15_000);

  it("no reintenta si fallan todas las consultas de reconciliación: estado desconocido", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    let registerReads = 0;
    const posts: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts.push(target);
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("/documents?skip=")) {
        registerReads += 1;
        // La foto previa se lee; después el registro deja de responder.
        return registerReads === 1
          ? Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) })
          : Promise.resolve({ ok: false, status: 503, json: vi.fn().mockResolvedValue({}) });
      }
      return Promise.reject(new TypeError("Failed to fetch"));
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    expect(posts).toHaveLength(1);
  }, 20_000);

  it("tras refrescar un 401, la recuperación usa el token nuevo", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument } = await import("./index");

    const postTokens: (string | null)[] = [];
    let uploadCalls = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      const method = (init?.method ?? "GET").toUpperCase();
      const headers = (init?.headers ?? {}) as Record<string, string>;
      if (method === "POST") {
        postTokens.push(headers.Authorization ?? null);
        uploadCalls += 1;
        // Primera: token caducado. Segunda (reintento con el token nuevo): la red se pierde.
        if (uploadCalls === 1) {
          return Promise.resolve({ ok: false, status: 401, json: vi.fn().mockResolvedValue({}) });
        }
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("/documents?skip=")) {
        return Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) });
      }
      return Promise.reject(new TypeError("Failed to fetch"));
    });
    // El refrescador tiene que venir del MISMO registro de módulos que ./index (afterEach hace
    // resetModules), o refreshAuthToken no lo vería.
    const { setAuthTokenRefresher } = await import("./auth-refresh");
    setAuthTokenRefresher(() => Promise.resolve("tok-nuevo"));

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      /No se pudo completar la subida/,
    );

    // El último POST (el reintento por el proxy) va con el token refrescado, no con el caducado.
    expect(postTokens.at(-1)).toBe("Bearer tok-nuevo");
    const { setAuthTokenRefresher: clearRefresher } = await import("./auth-refresh");
    clearRefresher(null);
  }, 20_000);

  it("lee el registro por páginas y encuentra el documento en la última", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/api");
    const { uploadDocument } = await import("./index");

    const firstPage = Array.from({ length: 100 }, (_, index) => ({
      id: `doc-viejo-${index}`,
      filename: `viejo-${index}.pdf`,
      document_type: "contract",
      file_size_bytes: 8,
    }));
    const secondPage = [
      {
        id: "doc-nuevo",
        filename: "contract.pdf",
        document_type: "contract",
        file_size_bytes: 8,
      },
    ];

    let uploaded = false;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "POST") {
        // El servidor guarda el documento y el navegador pierde la respuesta.
        uploaded = true;
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      if (target.includes("backend-url")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
        });
      }
      if (target.includes("skip=0&limit=100")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ items: firstPage, total_count: 101 }),
        });
      }
      if (target.includes("skip=100&limit=100")) {
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({
            items: uploaded ? secondPage : [],
            total_count: uploaded ? 101 : 100,
          }),
        });
      }
      return Promise.resolve({ ok: true, json: vi.fn().mockResolvedValue({ items: [] }) });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).resolves.toEqual({
      id: "doc-nuevo",
      task_id: null,
    });
  }, 20_000);

  it("prefers an explicit fresh auth token override for direct uploads", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
    mockDocumentRegisterBeforeUpload();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-1", task_id: "task-1" }),
    });

    const file = new File(["contract"], "contract.pdf", {
      type: "application/pdf",
    });

    await uploadDocument("proj_live_001", file, "contract", {
      token: "fresh-token-456",
    });

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/projects/proj_live_001/documents"),
      expect.objectContaining({
        headers: {
          Authorization: "Bearer fresh-token-456",
          "X-Tenant-ID": "tenant-001",
        },
      }),
    );
  });
});
