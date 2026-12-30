import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mockedAxiosClient = vi.hoisted(() => {
  const requestHandlers: Array<{
    fulfilled?: (config: { headers?: Record<string, string> }) => unknown;
  }> = [];
  const responseHandlers: Array<{
    rejected?: (error: { response?: { status?: number } }) => Promise<never>;
  }> = [];

  return {
    request: vi.fn(),
    interceptors: {
      request: {
        handlers: requestHandlers,
        use: vi.fn(
          (fulfilled: (config: { headers?: Record<string, string> }) => unknown) => {
            requestHandlers.push({ fulfilled });
            return requestHandlers.length - 1;
          },
        ),
      },
      response: {
        handlers: responseHandlers,
        use: vi.fn(
          (
            _fulfilled: ((response: unknown) => unknown) | undefined,
            rejected: ((error: { response?: { status?: number } }) => Promise<never>) | undefined,
          ) => {
            responseHandlers.push({ rejected });
            return responseHandlers.length - 1;
          },
        ),
      },
    },
  };
});

const mockedAxiosModule = vi.hoisted(() => ({
  create: vi.fn(() => mockedAxiosClient),
}));

const mockedStore = vi.hoisted(() => ({
  clear: vi.fn(),
  getState: vi.fn().mockReturnValue({
    token: "token-123",
    tenantId: "tenant-001",
    clear: undefined as unknown,
  }),
}));

const mockedEnv = vi.hoisted(() => ({
  APP_MODE: "production" as "production" | "demo",
}));

const mockedToast = vi.hoisted(() => vi.fn());

vi.mock("axios", () => ({
  default: mockedAxiosModule,
}));

vi.mock("axios/dist/browser/axios.cjs", () => ({
  default: mockedAxiosModule,
}));

import {
  setAuthTokenRefresher,
  isRequestTimeoutError,
  DEFAULT_REQUEST_TIMEOUT_MS,
  LONG_REQUEST_TIMEOUT_MS,
} from "./auth-refresh";
import {
  apiClient,
  orvalApiClient,
  resetAuthFailureStateForTests,
  setBrowserLocationAdapterForTests,
} from "./client";

mockedStore.getState.mockReturnValue({
  token: "token-123",
  tenantId: "tenant-001",
  clear: mockedStore.clear,
});

vi.mock("@/stores/auth", () => ({
  useAuthStore: {
    getState: mockedStore.getState,
  },
}));

vi.mock("@/config/env", () => ({
  env: mockedEnv,
}));

vi.mock("@/lib/ui/toast", () => ({
  showToast: mockedToast,
}));

const createCallArgs = mockedAxiosModule.create.mock.calls.map(
  (call) => (call as unknown as unknown[])[0],
);

describe("apiClient auth interceptor", () => {
  let redirectSpy: () => void;
  let currentPathname = "/";

  afterEach(() => {
    setAuthTokenRefresher(null);
    mockedAxiosClient.request.mockReset();
    mockedStore.clear.mockClear();
    mockedToast.mockClear();
    setBrowserLocationAdapterForTests(null);
  });

  beforeEach(() => {
    mockedEnv.APP_MODE = "production";
    resetAuthFailureStateForTests();
    currentPathname = "/";
    redirectSpy = vi.fn();
    setBrowserLocationAdapterForTests({
      getPathname: () => currentPathname,
      redirectToSignIn: redirectSpy,
    });
  });

  const getRejectedHandler = () => {
    const clientWithInterceptors = apiClient as unknown as {
      interceptors?: {
        response?: {
          handlers?: Array<{
            rejected?: (error: {
              response?: { status?: number };
            }) => Promise<never>;
          }>;
        };
      };
    };

    return clientWithInterceptors.interceptors?.response?.handlers?.[0]
      ?.rejected;
  };

  it("attaches auth token and tenant id from auth store", async () => {
    const clientWithInterceptors = apiClient as unknown as {
      interceptors?: {
        request?: {
          handlers?: Array<{
            fulfilled?: (config: {
              headers?: Record<string, string>;
            }) => Promise<{
              headers: Record<string, string>;
            }>;
          }>;
        };
      };
    };
    const handler =
      clientWithInterceptors.interceptors?.request?.handlers?.[0]?.fulfilled;
    expect(handler).toBeTypeOf("function");

    const config = await handler!({ headers: {} as Record<string, string> });
    expect(config.headers.Authorization).toBe("Bearer token-123");
    expect(config.headers["X-Tenant-ID"]).toBe("tenant-001");
  });

  it("exports a callable Orval mutator that delegates through the shared axios client", async () => {
    mockedAxiosClient.request.mockResolvedValue({ data: { ok: true } });

    await expect(
      orvalApiClient<{ ok: boolean }>({
        url: "/documents",
        method: "GET",
      }),
    ).resolves.toEqual({ ok: true });

    expect(mockedAxiosClient.request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/documents",
        method: "GET",
      }),
    );
  });

  it("normalizes generated /api/v1 paths before delegating through the shared axios client", async () => {
    mockedAxiosClient.request.mockResolvedValue({ data: { ok: true } });

    await expect(
      orvalApiClient<{ ok: boolean }>({
        url: "/api/v1/projects/proj-1/alerts",
        method: "GET",
      }),
    ).resolves.toEqual({ ok: true });

    expect(mockedAxiosClient.request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/projects/proj-1/alerts",
        method: "GET",
      }),
    );
  });

  it("clears auth state and redirects to the canonical sign-in route on 401", async () => {
    currentPathname = "/projects";

    const rejected = getRejectedHandler();

    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });

    expect(mockedStore.clear).toHaveBeenCalledTimes(1);
    expect(mockedToast).toHaveBeenCalledWith("Tu sesión ha caducado. Vuelve a iniciar sesión.");
    expect(redirectSpy).toHaveBeenCalledTimes(1);
  });

  it("still redirects real workspace requests even when the demo environment is enabled", async () => {
    mockedEnv.APP_MODE = "demo";
    currentPathname = "/projects/project-123";

    const rejected = getRejectedHandler();

    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });

    expect(mockedStore.clear).toHaveBeenCalledTimes(1);
    expect(mockedToast).toHaveBeenCalledWith("Tu sesión ha caducado. Vuelve a iniciar sesión.");
    expect(redirectSpy).toHaveBeenCalledTimes(1);
  });

  it("does not redirect explicit demo routes on 401", async () => {
    mockedEnv.APP_MODE = "demo";
    currentPathname = "/demo/projects/demo-001";

    const rejected = getRejectedHandler();

    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });

    expect(mockedStore.clear).toHaveBeenCalledTimes(1);
    expect(mockedToast).not.toHaveBeenCalled();
    expect(redirectSpy).not.toHaveBeenCalled();
  });

  it("suppresses duplicate toasts and redirects when multiple 401s land together", async () => {
    currentPathname = "/projects";

    const rejected = getRejectedHandler();

    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });
    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });

    expect(mockedStore.clear).toHaveBeenCalledTimes(2);
    expect(mockedToast).toHaveBeenCalledTimes(1);
    expect(redirectSpy).toHaveBeenCalledTimes(1);
  });

  it("treats legacy auth aliases as auth pages and avoids redirect loops", async () => {
    currentPathname = "/login";

    const rejected = getRejectedHandler();

    await expect(rejected?.({ response: { status: 401 } })).rejects.toEqual({
      response: { status: 401 },
    });

    expect(mockedStore.clear).toHaveBeenCalledTimes(1);
    expect(mockedToast).not.toHaveBeenCalled();
    expect(redirectSpy).not.toHaveBeenCalled();
  });

  describe("401 refresh-and-retry", () => {
    type Rejected = (error: unknown) => Promise<unknown>;

    it("refreshes the token and replays the request once, without signing the user out", async () => {
      currentPathname = "/projects";
      setAuthTokenRefresher(vi.fn().mockResolvedValue("fresh-token"));
      mockedAxiosClient.request.mockResolvedValue({ data: { ok: true } });

      const config = { headers: {} as Record<string, string>, url: "/projects" };
      const result = await (getRejectedHandler() as unknown as Rejected)({
        response: { status: 401 },
        config,
      });

      expect(result).toEqual({ data: { ok: true } });
      expect(mockedAxiosClient.request).toHaveBeenCalledTimes(1);
      expect(mockedAxiosClient.request).toHaveBeenCalledWith(
        expect.objectContaining({
          _authRetried: true,
          headers: expect.objectContaining({ Authorization: "Bearer fresh-token" }),
        }),
      );
      expect(mockedStore.clear).not.toHaveBeenCalled();
      expect(mockedToast).not.toHaveBeenCalled();
      expect(redirectSpy).not.toHaveBeenCalled();
    });

    it("signs out with the Spanish toast only when the retried request is also rejected with 401", async () => {
      currentPathname = "/projects";
      const refresher = vi.fn().mockResolvedValue("fresh-token");
      setAuthTokenRefresher(refresher);
      const rejected = getRejectedHandler() as unknown as Rejected;
      // The replay goes back through the interceptor, exactly as axios does.
      mockedAxiosClient.request.mockImplementation((cfg: unknown) =>
        rejected({ response: { status: 401 }, config: cfg }),
      );

      await expect(
        rejected({ response: { status: 401 }, config: { headers: {} } }),
      ).rejects.toMatchObject({ response: { status: 401 } });

      expect(refresher).toHaveBeenCalledTimes(1);
      expect(mockedAxiosClient.request).toHaveBeenCalledTimes(1);
      expect(mockedStore.clear).toHaveBeenCalledTimes(1);
      expect(mockedToast).toHaveBeenCalledWith(
        "Tu sesión ha caducado. Vuelve a iniciar sesión.",
      );
      expect(redirectSpy).toHaveBeenCalledTimes(1);
    });

    it("signs out immediately when the token cannot be refreshed", async () => {
      currentPathname = "/projects";
      setAuthTokenRefresher(vi.fn().mockResolvedValue(null));

      await expect(
        (getRejectedHandler() as unknown as Rejected)({
          response: { status: 401 },
          config: { headers: {} },
        }),
      ).rejects.toMatchObject({ response: { status: 401 } });

      expect(mockedAxiosClient.request).not.toHaveBeenCalled();
      expect(redirectSpy).toHaveBeenCalledTimes(1);
    });

    it("shares one refresh between concurrent 401s", async () => {
      currentPathname = "/projects";
      const refresher = vi.fn().mockResolvedValue("fresh-token");
      setAuthTokenRefresher(refresher);
      mockedAxiosClient.request.mockResolvedValue({ data: 1 });
      const rejected = getRejectedHandler() as unknown as Rejected;

      await Promise.all([
        rejected({ response: { status: 401 }, config: { headers: {} } }),
        rejected({ response: { status: 401 }, config: { headers: {} } }),
        rejected({ response: { status: 401 }, config: { headers: {} } }),
      ]);

      expect(refresher).toHaveBeenCalledTimes(1);
      expect(mockedAxiosClient.request).toHaveBeenCalledTimes(3);
    });
  });

  describe("request timeout", () => {
    it("creates the client with a 30 s default timeout", () => {
      expect(DEFAULT_REQUEST_TIMEOUT_MS).toBe(30_000);
      expect(createCallArgs[0]).toMatchObject({ timeout: 30_000 });
    });

    it("widens the timeout for blob downloads and FormData uploads only", async () => {
      const handler = (
        apiClient as unknown as {
          interceptors: {
            request: {
              handlers: Array<{
                fulfilled: (c: Record<string, unknown>) => Promise<Record<string, unknown>>;
              }>;
            };
          };
        }
      ).interceptors.request.handlers[0].fulfilled;

      const json = await handler({ headers: {}, timeout: 30_000 });
      const blob = await handler({ headers: {}, timeout: 30_000, responseType: "blob" });
      const upload = await handler({ headers: {}, timeout: 30_000, data: new FormData() });
      const explicit = await handler({ headers: {}, timeout: 5_000, responseType: "blob" });

      expect(json.timeout).toBe(30_000);
      expect(blob.timeout).toBe(LONG_REQUEST_TIMEOUT_MS);
      expect(upload.timeout).toBe(LONG_REQUEST_TIMEOUT_MS);
      expect(explicit.timeout).toBe(5_000);
    });

    it("recognises axios and fetch timeouts", () => {
      expect(isRequestTimeoutError({ code: "ECONNABORTED" })).toBe(true);
      expect(isRequestTimeoutError({ name: "RequestTimeoutError" })).toBe(true);
      expect(isRequestTimeoutError(new Error("boom"))).toBe(false);
    });

    it("does not sign the user out on a timeout", async () => {
      currentPathname = "/projects";
      const error = { code: "ECONNABORTED", message: "timeout of 30000ms exceeded" };

      await expect(
        (getRejectedHandler() as unknown as (e: unknown) => Promise<unknown>)(error),
      ).rejects.toBe(error);

      expect(mockedStore.clear).not.toHaveBeenCalled();
      expect(redirectSpy).not.toHaveBeenCalled();
    });
  });
});
