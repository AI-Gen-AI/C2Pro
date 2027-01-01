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
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-uat", task_id: "task-uat" }),
    });
    await uploadDocument("p-uat", new File(["PDF"], "contract.pdf", { type: "application/pdf" }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      "https://c2pro-integrated-uat-api-pilot.up.railway.app/api/v1/projects/p-uat/documents",
      expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
    );
  });

  it("uploads directly to the backend (bypassing the Vercel proxy) when an absolute backend URL is available", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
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
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: vi.fn().mockResolvedValue({ id: "doc-1", task_id: "task-1" }),
    });

    const file = new File(["budget"], "budget.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });

    await uploadDocument("proj_live_001", file, "budget");

    // Call 0 is the backend-url lookup; call 1 is the document POST.
    const [, init] = fetchMock.mock.calls[1]!;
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

  it("prefers an explicit fresh auth token override for direct uploads", async () => {
    const { uploadDocument } = await import("./index");

    mockBackendUrl("https://backend.example/api/v1");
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

  it("cuando la petición se queda sin respuesta no da la subida por aceptada ni reintenta", async () => {
    // Defecto del piloto: el navegador pierde la respuesta (CORS o un 500 sin cabeceras) y el
    // documento puede haber quedado guardado. Sin respuesta no se puede afirmar nada: no se
    // reintenta (duplicaría) ni se da por aceptada (podría ser el documento de otra subida).
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    const posts: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const target = String(url);
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts.push(target);
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });

    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    // Un único POST: nada de reintentos a ciegas.
    expect(posts).toHaveLength(1);
  });

  it("tras refrescar un 401, la repetición usa el token nuevo", async () => {
    const { uploadDocument } = await import("./index");

    const postTokens: (string | null)[] = [];
    let uploadCalls = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      const headers = (init?.headers ?? {}) as Record<string, string>;
      if (method === "POST") {
        postTokens.push(headers.Authorization ?? null);
        uploadCalls += 1;
        if (uploadCalls === 1) {
          return Promise.resolve({ ok: false, status: 401, json: vi.fn().mockResolvedValue({}) });
        }
        return Promise.resolve({
          ok: true,
          json: vi.fn().mockResolvedValue({ id: "doc-repetido", task_id: "task-1" }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });
    const { setAuthTokenRefresher } = await import("./auth-refresh");
    setAuthTokenRefresher(() => Promise.resolve("tok-nuevo"));

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).resolves.toEqual({
      id: "doc-repetido",
      task_id: "task-1",
    });

    expect(postTokens).toEqual(["Bearer token-123", "Bearer tok-nuevo"]);
    setAuthTokenRefresher(null);
  });

  it("si la repetición tras el 401 se queda sin respuesta, tampoco se da por aceptada", async () => {
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    let uploadCalls = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "POST") {
        uploadCalls += 1;
        if (uploadCalls === 1) {
          return Promise.resolve({ ok: false, status: 401, json: vi.fn().mockResolvedValue({}) });
        }
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });
    const { setAuthTokenRefresher } = await import("./auth-refresh");
    setAuthTokenRefresher(() => Promise.resolve("tok-nuevo"));

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    expect(uploadCalls).toBe(2);
    setAuthTokenRefresher(null);
  });

  it("respuesta perdida con el documento ya guardado: estado desconocido y ninguna lectura de reconciliación", async () => {
    // El caso que rompía el piloto: el POST llega y el backend guarda, pero el navegador no ve la
    // respuesta. Sin respuesta no se puede saber, así que no se lee el registro para adivinar.
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    const metodos: string[] = [];
    const lecturasDelRegistro: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const metodo = (init?.method ?? "GET").toUpperCase();
      metodos.push(metodo);
      if (metodo === "GET" && String(url).includes("/documents")) {
        lecturasDelRegistro.push(String(url));
      }
      if (metodo === "POST") {
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    // Un POST y nada más: ni un segundo POST ni un GET al registro para deducir qué pasó.
    expect(metodos.filter((m) => m === "POST")).toHaveLength(1);
    expect(lecturasDelRegistro).toHaveLength(0);
  });

  it("respuesta perdida sin documento guardado: el mismo estado desconocido, sin reintento", async () => {
    const { uploadDocument, UPLOAD_UNKNOWN_STATE_MESSAGE } = await import("./index");

    let posts = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts += 1;
        return Promise.reject(new TypeError("Load failed"));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    // El usuario ve lo mismo que si sí se hubiera guardado: no se puede distinguir, y por eso
    // se le pide mirar la lista en vez de afirmar cualquiera de las dos cosas.
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toThrow(
      UPLOAD_UNKNOWN_STATE_MESSAGE,
    );
    expect(posts).toBe(1);
  });

  it("el error de estado desconocido lleva nombre propio para que la interfaz lo distinga", async () => {
    const { uploadDocument } = await import("./index");
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toMatchObject({
      name: "UploadUnknownStateError",
    });
  });

  it("si la sesión cambia mientras se refresca, la subida no se repite bajo otra identidad", async () => {
    const { uploadDocument } = await import("./index");
    const { setAuthContext, setAuthTokenRefresher } = await import("./auth-refresh");

    setAuthContext({ userId: "u1", sessionId: "s1", orgId: null, tenantId: "tenant-001" });

    let posts = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts += 1;
        return Promise.resolve({ ok: false, status: 401, json: vi.fn().mockResolvedValue({}) });
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    setAuthTokenRefresher(async () => {
      // Otra persona inicia sesión mientras se refresca el token.
      setAuthContext({ userId: "u2", sessionId: "s2", orgId: null, tenantId: "tenant-001" });
      return "tok-otra-sesion";
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toMatchObject({
      name: "AuthContextChangedError",
    });
    // Un único POST: la subida no se repite con las credenciales de otra sesión.
    expect(posts).toBe(1);

    setAuthTokenRefresher(null);
    setAuthContext(null);
  });

  it("202 con cuerpo ilegible: la subida está aceptada y se dice así, sin reintentar", async () => {
    const { uploadDocument, UPLOAD_ACCEPTED_UNREADABLE_MESSAGE } = await import("./index");

    let posts = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        posts += 1;
        // 2xx: el servidor aceptó. El cuerpo llega cortado o ilegible.
        return Promise.resolve({
          ok: true,
          status: 202,
          json: vi.fn().mockRejectedValue(new SyntaxError("Unexpected end of JSON input")),
        });
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    await expect(uploadDocument("proj_live_001", file, "contract")).rejects.toMatchObject({
      name: "UploadAcceptedWithoutDetailsError",
      message: UPLOAD_ACCEPTED_UNREADABLE_MESSAGE,
    });
    // Aceptada no se repite: un único POST.
    expect(posts).toBe(1);
  });

  it("un 500 que sí llega con CORS se trata como estado incierto: el servidor pudo guardar antes de fallar", async () => {
    // Con el arreglo del backend (#1574) el navegador ya lee el 500. Ese 500 no dice si el archivo
    // se guardó antes de fallar, así que se trata como la respuesta perdida: mensaje de estado
    // desconocido, sin invitar a reintentar y con la lista para comprobar.
    const { uploadDocument } = await import("./index");

    let posts = 0;
    const lecturasDelRegistro: string[] = [];
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const metodo = (init?.method ?? "GET").toUpperCase();
      if (metodo === "POST") {
        posts += 1;
        return Promise.resolve({
          ok: false,
          status: 500,
          headers: new Headers({ "access-control-allow-origin": "https://c2pro.io" }),
          json: vi.fn().mockResolvedValue({ error_code: "INTERNAL_SERVER_ERROR" }),
        });
      }
      if (String(url).includes("/documents")) {
        lecturasDelRegistro.push(String(url));
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    const error = await uploadDocument("proj_live_001", file, "contract").catch((e: Error) => e);

    expect((error as Error).name).toBe("UploadUnknownStateError");
    expect((error as Error).message).toMatch(/no sabemos si la subida llegó/i);
    expect((error as Error).message).toContain("500");
    // Sin reintento a ciegas y sin lectura del registro para deducir qué pasó.
    expect(posts).toBe(1);
    expect(lecturasDelRegistro).toHaveLength(0);
  });

  it("un 4xx sí se informa con su código: ahí el servidor rechazó la subida", async () => {
    const { uploadDocument } = await import("./index");

    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET").toUpperCase() === "POST") {
        return Promise.resolve({
          ok: false,
          status: 422,
          json: vi.fn().mockResolvedValue({ detail: "El tipo de documento no es válido." }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: vi.fn().mockResolvedValue({ apiBaseUrl: "https://backend.example/api/v1" }),
      });
    });

    const file = new File(["contract"], "contract.pdf", { type: "application/pdf" });
    const error = await uploadDocument("proj_live_001", file, "contract").catch((e: Error) => e);

    expect((error as Error).message).toBe("El tipo de documento no es válido.");
    expect((error as Error).name).not.toBe("UploadUnknownStateError");
  });
});
