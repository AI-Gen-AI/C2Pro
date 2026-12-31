/**
 * G5 security fix (PR #1420): a 401 may only be replayed, or sign the user out, under the SAME
 * auth context (user, session, org, tenant) the request was sent with. Deterministic tests for the
 * three transport paths (axios apiClient, fetchApiJson, uploadDocument) and the refresh primitive.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import axios from "axios/dist/browser/axios.cjs";

const A = { userId: "uA", sessionId: "sA", orgId: "oA", tenantId: "tenant-A" };
const B = { userId: "uB", sessionId: "sB", orgId: "oB", tenantId: "tenant-B" };
const toastText = () => document.getElementById("c2pro-global-toast")?.textContent ?? null;
const SPANISH_EXPIRED = "Tu sesión ha caducado. Vuelve a iniciar sesión.";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}
const json = (status: number, body: unknown = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Loaded = Awaited<ReturnType<typeof importAll>>;
let loaded: Loaded;

async function importAll() {
  const refresh = await import("./auth-refresh");
  const client = await import("./client");
  const http = await import("./services/http");
  const index = await import("./index");
  const { useAuthStore } = await import("@/stores/auth");
  return { refresh, client, http, index, useAuthStore };
}

beforeAll(async () => {
  // The vmThreads pool shares the module/mock registry between files in a worker: make sure no
  // other suite's mocks or cached modules reach this one, and leave nothing behind (afterAll).
  for (const id of ["axios", "axios/dist/browser/axios.cjs", "@/lib/api/client", "@/stores/auth"]) {
    vi.doUnmock(id);
  }
  vi.resetModules();
  // Absolute API base: uploads go straight to it, with no same-origin lookup fetch.
  vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.test/api/v1");
  loaded = await importAll();
});
afterAll(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

/** Fresh state per test without resetting the module registry (shared worker, vmThreads). */
async function load() {
  const { refresh, client, http, index, useAuthStore } = loaded;
  refresh.setAuthContext(null);
  refresh.setAuthTokenRefresher(null);
  useAuthStore.setState({ token: null, tenantId: null });
  const redirect = vi.fn();
  client.setBrowserLocationAdapterForTests({ getPathname: () => "/projects", redirectToSignIn: redirect });
  client.resetAuthFailureStateForTests();

  const signIn = (ctx: typeof A, token: string) => {
    refresh.setAuthContext(ctx);
    useAuthStore.setState({ token, tenantId: ctx.tenantId });
  };
  document.getElementById("c2pro-global-toast")?.remove();
  return { refresh, client, http, index, useAuthStore, redirect, signIn };
}

describe("auth context: axios apiClient (real interceptors, fake adapter)", () => {
  type Seen = { auth: string | null; tenant: string | null; data: unknown; method?: string };
  /** Replace the network: each call is recorded; `script` decides the response (status or promise). */
  function network(t: Awaited<ReturnType<typeof load>>, script: (call: number) => number | Promise<number>) {
    const seen: Seen[] = [];
    t.client.apiClient.defaults.adapter = (async (config: any) => {
      seen.push({
        auth: config.headers.get("Authorization"),
        tenant: config.headers.get("X-Tenant-ID"),
        data: config.data,
        method: config.method,
      });
      const status = await script(seen.length);
      if (status === 401) {
        throw new axios.AxiosError("401", "ERR_BAD_REQUEST", config, null, {
          status: 401,
          statusText: "Unauthorized",
          headers: {},
          config,
          data: {},
        });
      }
      return { data: { ok: true }, status, statusText: "OK", headers: {}, config };
    }) as never;
    return seen;
  }

  it.each(["post", "patch"] as const)(
    "context switches A→B before the 401 arrives: a %s is not replayed under B and B is not logged out",
    async (method) => {
      const t = await load();
      t.signIn(A, "tok-A");
      const gate = deferred<number>();
      const seen = network(t, () => gate.promise);
      const refresherB = vi.fn().mockResolvedValue("tok-B2");

      const pending = t.client.apiClient.request({ url: "/x", method, data: { a: 1 } });
      await vi.waitFor(() => expect(seen).toHaveLength(1));
      expect(seen[0]).toMatchObject({ auth: "Bearer tok-A", tenant: "tenant-A" });
      t.signIn(B, "tok-B");
      t.refresh.setAuthTokenRefresher(refresherB);
      gate.resolve(401);

      await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
      expect(seen).toHaveLength(1);
      expect(refresherB).not.toHaveBeenCalled();
      expect(t.useAuthStore.getState()).toMatchObject({ token: "tok-B", tenantId: "tenant-B" });
      expect(toastText()).toBeNull();
      expect(t.redirect).not.toHaveBeenCalled();
    },
  );

  it("context switches DURING the refresh: no replay under B, B keeps its session", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const seen = network(t, () => 401);
    const refreshA = deferred<string | null>();
    t.refresh.setAuthTokenRefresher(() => refreshA.promise);

    const pending = t.client.apiClient.request({ url: "/x", method: "post", data: {} });
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 0));
    t.signIn(B, "tok-B");
    t.refresh.setAuthTokenRefresher(vi.fn().mockResolvedValue("tok-B2"));
    refreshA.resolve("tok-A2");

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(seen).toHaveLength(1);
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(toastText()).toBeNull();
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("a late 401 after logout/login does not clear the new session", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const gate = deferred<number>();
    const seen = network(t, () => gate.promise);

    const pending = t.client.apiClient.request({ url: "/x", method: "get" });
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    t.refresh.setAuthContext(null); // logout
    t.signIn({ ...A, sessionId: "sA-new" }, "tok-A-new"); // login again, same user
    gate.resolve(401);

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(t.useAuthStore.getState().token).toBe("tok-A-new");
    expect(toastText()).toBeNull();
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("same context: refresh replays once with the ORIGINAL identity headers; a second 401 redirects once", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    t.refresh.setAuthTokenRefresher(async () => {
      t.useAuthStore.setState({ token: "tok-A2" });
      return "tok-A2";
    });
    const seen = network(t, () => 401);

    await expect(
      t.client.apiClient.request({ url: "/x", method: "patch", data: { n: 1 } }),
    ).rejects.toBeDefined();

    expect(seen).toHaveLength(2);
    expect(seen[1]).toMatchObject({ auth: "Bearer tok-A2", tenant: "tenant-A", method: "patch" });
    expect(seen[1].data).toBe(seen[0].data);
    expect(toastText()).toBe(SPANISH_EXPIRED);
    expect(t.redirect).toHaveBeenCalledTimes(1);
  });

  it("same context: a refreshed 401 request that then succeeds is not logged out", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    t.refresh.setAuthTokenRefresher(async () => "tok-A2");
    const seen = network(t, (call) => (call === 1 ? 401 : 200));

    await expect(t.client.apiClient.request({ url: "/x", method: "post", data: {} })).resolves.toMatchObject({
      status: 200,
    });
    expect(seen).toHaveLength(2);
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("explicit credentials for A while the session is B: 401 is not refreshed, replayed or logged out", async () => {
    const t = await load();
    t.signIn(B, "tok-B");
    const refresherB = vi.fn().mockResolvedValue("tok-B2");
    t.refresh.setAuthTokenRefresher(refresherB);
    const seen = network(t, () => 401);

    await expect(
      t.client.apiClient.request({
        url: "/x",
        method: "post",
        data: {},
        headers: { Authorization: "Bearer tok-A", "X-Tenant-ID": "tenant-A" },
      }),
    ).rejects.toBeDefined();

    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatchObject({ auth: "Bearer tok-A", tenant: "tenant-A" });
    expect(refresherB).not.toHaveBeenCalled();
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("the replay never re-reads token/tenant from the store", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    // The store is changed (without a context change) between the original send and the replay.
    t.refresh.setAuthTokenRefresher(async () => {
      t.useAuthStore.setState({ token: "tok-OTHER", tenantId: "tenant-OTHER" });
      return "tok-A2";
    });
    const seen = network(t, (call) => (call === 1 ? 401 : 200));

    await t.client.apiClient.request({ url: "/x", method: "get" });
    expect(seen[1]).toMatchObject({ auth: "Bearer tok-A2", tenant: "tenant-A" });
  });
});

describe("auth context: fetchApiJson", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it.each(["POST", "PATCH"])(
    "context switches A→B before the 401 arrives: a %s is not replayed under B and B is not logged out",
    async (method) => {
      const t = await load();
      t.signIn(A, "tok-A");
      const resp = deferred<Response>();
      fetchMock.mockReturnValueOnce(resp.promise);
      const pending = t.http.fetchApiJson("projects", { method, body: "{}" });
      expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
        authorization: "Bearer tok-A",
        "x-tenant-id": "tenant-A",
      });
      const refresherB = vi.fn().mockResolvedValue("tok-B2");
      t.signIn(B, "tok-B");
      t.refresh.setAuthTokenRefresher(refresherB);
      resp.resolve(json(401));

      await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(refresherB).not.toHaveBeenCalled();
      expect(t.useAuthStore.getState().token).toBe("tok-B");
      expect(t.redirect).not.toHaveBeenCalled();
    },
  );

  it("context switches DURING the refresh: no replay, B keeps its session", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const refreshA = deferred<string | null>();
    t.refresh.setAuthTokenRefresher(() => refreshA.promise);
    fetchMock.mockResolvedValueOnce(json(401));
    const pending = t.http.fetchApiJson("projects", { method: "POST", body: "{}" });
    await vi.waitFor(() => expect(t.refresh.hasAuthTokenRefresher()).toBe(true));
    await Promise.resolve();
    t.signIn(B, "tok-B");
    t.refresh.setAuthTokenRefresher(vi.fn().mockResolvedValue("tok-B2"));
    refreshA.resolve("tok-A2");

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("a late 401 after logout/login does not clear the new session", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const resp = deferred<Response>();
    fetchMock.mockReturnValueOnce(resp.promise);
    const pending = t.http.fetchApiJson("projects");
    t.refresh.setAuthContext(null);
    t.signIn({ ...A, sessionId: "sA-new" }, "tok-A-new");
    resp.resolve(json(401));

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(t.useAuthStore.getState().token).toBe("tok-A-new");
    expect(t.redirect).not.toHaveBeenCalled();
    expect(toastText()).toBeNull();
  });

  it("same context: replays once with the original tenant and body; a double 401 redirects once", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    t.refresh.setAuthTokenRefresher(async () => "tok-A2");
    fetchMock.mockResolvedValueOnce(json(401)).mockResolvedValueOnce(json(401));

    await expect(
      t.http.fetchApiJson("projects", { method: "PATCH", body: '{"n":1}' }),
    ).rejects.toBeDefined();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const replay = fetchMock.mock.calls[1][1];
    expect(replay).toMatchObject({ method: "PATCH", body: '{"n":1}' });
    expect(replay.headers).toMatchObject({ authorization: "Bearer tok-A2", "x-tenant-id": "tenant-A" });
    expect(toastText()).toBe(SPANISH_EXPIRED);
    expect(t.redirect).toHaveBeenCalledTimes(1);
  });
});

describe("auth context: explicit credentials on fetchApiJson", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("explicit credentials for A while the session is B: no refresh, no replay, no logout, never B's token", async () => {
    const t = await load();
    t.signIn(B, "tok-B");
    const refresherB = vi.fn().mockResolvedValue("tok-B2");
    t.refresh.setAuthTokenRefresher(refresherB);
    fetchMock.mockResolvedValue(json(401));

    await expect(
      t.http.fetchApiJson("projects", {
        method: "POST",
        body: "{}",
        headers: { Authorization: "Bearer tok-A", "X-Tenant-ID": "tenant-A" },
      }),
    ).rejects.toBeDefined();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      authorization: "Bearer tok-A",
      "x-tenant-id": "tenant-A",
    });
    expect(refresherB).not.toHaveBeenCalled();
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("explicit credentials that ARE the current session's may sign out, still without a replay", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const refresherA = vi.fn().mockResolvedValue("tok-A2");
    t.refresh.setAuthTokenRefresher(refresherA);
    fetchMock.mockResolvedValue(json(401));

    await expect(
      t.http.fetchApiJson("projects", {
        headers: { Authorization: "Bearer tok-A", "X-Tenant-ID": "tenant-A" },
      }),
    ).rejects.toBeDefined();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(refresherA).not.toHaveBeenCalled();
    expect(t.redirect).toHaveBeenCalledTimes(1);
  });
});

describe("auth context: uploadDocument", () => {
  const fetchMock = vi.fn();
  let docResponses: Array<() => Response | Promise<Response>> = [];
  /** Upload POSTs only; the optional same-origin backend-url lookup is answered but not counted. */
  const docCalls = () => fetchMock.mock.calls.filter((c) => String(c[0]).endsWith("/documents"));
  beforeEach(() => {
    fetchMock.mockReset();
    docResponses = [];
    fetchMock.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes("backend-url")) {
        return Promise.resolve(json(200, { apiBaseUrl: "https://api.test/api/v1" }));
      }
      // La foto del registro que se toma antes de cada subida: responde vacía y no consume
      // ninguna de las respuestas preparadas para la subida.
      if (target.includes("/documents?limit=")) {
        return Promise.resolve(json(200, { items: [] }));
      }
      return Promise.resolve(docResponses.shift()!());
    });
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });
  const file = () => new File(["pdf"], "c.pdf", { type: "application/pdf" });

  it("context switches A→B before the 401 arrives: the upload is aborted, never re-sent under B", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const resp = deferred<Response>();
    docResponses.push(() => resp.promise);
    const pending = t.index.uploadDocument("proj-A", file());
    await vi.waitFor(() => expect(docCalls()).toHaveLength(1));
    expect(docCalls()[0][1].headers).toMatchObject({
      Authorization: "Bearer tok-A",
      "X-Tenant-ID": "tenant-A",
    });
    const refresherB = vi.fn().mockResolvedValue("tok-B2");
    t.signIn(B, "tok-B");
    t.refresh.setAuthTokenRefresher(refresherB);
    resp.resolve(json(401));

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(docCalls()).toHaveLength(1);
    expect(refresherB).not.toHaveBeenCalled();
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("context switches DURING the refresh: the upload is aborted", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const refreshA = deferred<string | null>();
    t.refresh.setAuthTokenRefresher(() => refreshA.promise);
    docResponses.push(() => json(401));
    const pending = t.index.uploadDocument("proj-A", file());
    await vi.waitFor(() => expect(docCalls()).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 0));
    t.signIn(B, "tok-B");
    t.refresh.setAuthTokenRefresher(vi.fn().mockResolvedValue("tok-B2"));
    refreshA.resolve("tok-A2");

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(docCalls()).toHaveLength(1);
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("a late 401 after logout/login does not clear the new session", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const resp = deferred<Response>();
    docResponses.push(() => resp.promise);
    const pending = t.index.uploadDocument("proj-A", file());
    await vi.waitFor(() => expect(docCalls()).toHaveLength(1));
    t.refresh.setAuthContext(null);
    t.signIn({ ...A, sessionId: "sA-new" }, "tok-A-new");
    resp.resolve(json(401));

    await expect(pending).rejects.toMatchObject({ code: "ERR_AUTH_CONTEXT_CHANGED" });
    expect(t.useAuthStore.getState().token).toBe("tok-A-new");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("authOverride for A while the session is B: 401 is not refreshed, replayed or logged out; B's token is never sent", async () => {
    const t = await load();
    t.signIn(B, "tok-B");
    const refresherB = vi.fn().mockResolvedValue("tok-B2");
    t.refresh.setAuthTokenRefresher(refresherB);
    docResponses.push(() => json(401), () => json(401));

    await expect(
      t.index.uploadDocument("proj-A", file(), "contract", { token: "tok-A", tenantId: "tenant-A" }),
    ).rejects.toBeDefined();

    expect(docCalls()).toHaveLength(1);
    expect(docCalls()[0][1].headers).toEqual({
      Authorization: "Bearer tok-A",
      "X-Tenant-ID": "tenant-A",
    });
    for (const call of fetchMock.mock.calls) {
      expect(JSON.stringify(call[1]?.headers ?? {})).not.toContain("tok-B");
    }
    expect(refresherB).not.toHaveBeenCalled();
    expect(t.useAuthStore.getState().token).toBe("tok-B");
    expect(t.redirect).not.toHaveBeenCalled();
  });

  it("authOverride that IS the current session may sign out, still without a replay", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    const refresherA = vi.fn().mockResolvedValue("tok-A2");
    t.refresh.setAuthTokenRefresher(refresherA);
    docResponses.push(() => json(401));

    await expect(
      t.index.uploadDocument("proj-A", file(), "contract", { token: "tok-A", tenantId: "tenant-A" }),
    ).rejects.toBeDefined();

    expect(docCalls()).toHaveLength(1);
    expect(refresherA).not.toHaveBeenCalled();
    expect(t.redirect).toHaveBeenCalledTimes(1);
  });

  it("same context: re-sends ALL original identity headers with the fresh token; a double 401 redirects once", async () => {
    const t = await load();
    t.signIn(A, "tok-A");
    t.refresh.setAuthTokenRefresher(async () => "tok-A2");
    docResponses.push(() => json(401), () => json(401));

    await expect(t.index.uploadDocument("proj-A", file())).rejects.toBeDefined();

    expect(docCalls()).toHaveLength(2);
    expect(docCalls()[1][0]).toBe("https://api.test/api/v1/projects/proj-A/documents");
    expect(docCalls()[1][1].headers).toEqual({
      Authorization: "Bearer tok-A2",
      "X-Tenant-ID": "tenant-A",
    });
    expect(docCalls()[1][1].body).toBeInstanceOf(FormData);
    expect(toastText()).toBe(SPANISH_EXPIRED);
    expect(t.redirect).toHaveBeenCalledTimes(1);
  });
});

describe("auth context: refresh primitive", () => {
  it("an older refresh's finally does not clear a newer in-flight refresh, and never feeds it", async () => {
    const t = await load();
    const olderRefresh = deferred<string | null>();
    const newerRefresh = deferred<string | null>();
    const refresherA = vi.fn(() => olderRefresh.promise);
    const refresherB = vi.fn(() => newerRefresh.promise);

    t.refresh.setAuthContext(A);
    t.refresh.setAuthTokenRefresher(refresherA);
    const keyA = t.refresh.getAuthContextKey();
    const forA = t.refresh.refreshAuthToken(keyA);

    t.refresh.setAuthContext(B);
    t.refresh.setAuthTokenRefresher(refresherB);
    const keyB = t.refresh.getAuthContextKey();
    const forB = t.refresh.refreshAuthToken(keyB);
    expect(refresherB).toHaveBeenCalledTimes(1);

    olderRefresh.resolve("tok-A2");
    await expect(forA).resolves.toEqual({ kind: "stale" });

    // The older promise's finally has run; B's refresh must still be the shared in-flight one.
    expect(t.refresh.refreshAuthToken(keyB)).toBe(forB);
    expect(refresherB).toHaveBeenCalledTimes(1);

    newerRefresh.resolve("tok-B2");
    await expect(forB).resolves.toEqual({ kind: "ok", token: "tok-B2" });
  });

  it("shares one refresh per context and refuses a key that is no longer current", async () => {
    const t = await load();
    const refresher = vi.fn().mockResolvedValue("tok");
    t.refresh.setAuthContext(A);
    t.refresh.setAuthTokenRefresher(refresher);
    const key = t.refresh.getAuthContextKey();

    const [one, two] = await Promise.all([t.refresh.refreshAuthToken(key), t.refresh.refreshAuthToken(key)]);
    expect(one).toEqual({ kind: "ok", token: "tok" });
    expect(two).toBe(one);
    expect(refresher).toHaveBeenCalledTimes(1);

    t.refresh.setAuthContext(B);
    await expect(t.refresh.refreshAuthToken(key)).resolves.toEqual({ kind: "stale" });
    expect(refresher).toHaveBeenCalledTimes(1);
  });
});
