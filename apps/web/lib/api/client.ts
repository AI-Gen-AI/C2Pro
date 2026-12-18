import axios from "axios/dist/browser/axios.cjs";
import type {
  AxiosError,
  AxiosResponse,
  AxiosRequestConfig,
  InternalAxiosRequestConfig,
} from "axios";
import { env } from "@/config/env";
import {
  DEFAULT_REQUEST_TIMEOUT_MS,
  LONG_REQUEST_TIMEOUT_MS,
  REQUEST_TIMEOUT_MESSAGE,
  SESSION_EXPIRED_MESSAGE,
  AuthContextChangedError,
  explicitCredentialsMatchSession,
  getAuthContextKey,
  isAuthContextChangedError,
  isRequestTimeoutError,
  refreshAuthToken,
  setAuthContext,
  setAuthTokenRefresher,
} from "@/lib/api/auth-refresh";
import { showToast } from "@/lib/ui/toast";
import { isExplicitDemoRoute } from "@/stores/app-mode";
import { useAuthStore } from "@/stores/auth";

export {
  DEFAULT_REQUEST_TIMEOUT_MS,
  LONG_REQUEST_TIMEOUT_MS,
  REQUEST_TIMEOUT_MESSAGE,
  SESSION_EXPIRED_MESSAGE,
  isAuthContextChangedError,
  isRequestTimeoutError,
  refreshAuthToken,
  setAuthTokenRefresher,
};

export const apiClient = axios.create({
  baseURL: env.API_BASE_URL,
  timeout: DEFAULT_REQUEST_TIMEOUT_MS,
});

interface BrowserLocationAdapter {
  getPathname(): string;
  redirectToSignIn(): void;
}

const defaultBrowserLocationAdapter: BrowserLocationAdapter = {
  getPathname() {
    return window.location.pathname ?? "/";
  },
  redirectToSignIn() {
    window.location.assign("/sign-in");
  },
};

let browserLocationAdapter: BrowserLocationAdapter = defaultBrowserLocationAdapter;

export async function orvalApiClient<T>(
  config: AxiosRequestConfig,
): Promise<T> {
  const response = await apiClient.request<T>({
    ...config,
    url: normalizeGeneratedApiUrl(config.url),
  });
  return response.data;
}

let authRedirectInFlight = false;

type ContextConfig = InternalAxiosRequestConfig & {
  _authRetried?: boolean;
  /** Auth context under which this request's credentials were attached (set once, at send). */
  _authContextKey?: string;
  /** Caller supplied Authorization and/or X-Tenant-ID: not bound to the session key. */
  _explicitAuth?: { token: string | null; tenantId: string | null };
};

const headerValue = (headers: unknown, name: string): string | null => {
  if (!headers) return null;
  const h = headers as { get?: (n: string) => unknown } & Record<string, unknown>;
  const raw = typeof h.get === "function" ? h.get(name) : h[name];
  return typeof raw === "string" && raw.length > 0 ? raw : null;
};

const attachAuthToken = (config: InternalAxiosRequestConfig) => {
  const contextConfig = config as ContextConfig;
  const headers = config.headers ?? {};

  // A replay keeps the identity headers it was first sent with (plus the refreshed token set by
  // the response interceptor): never re-read token/tenant from whatever the store holds now.
  if (contextConfig._authContextKey === undefined) {
    contextConfig._authContextKey = getAuthContextKey();
    const explicitAuth = headerValue(headers, "Authorization");
    const explicitTenant = headerValue(headers, "X-Tenant-ID");
    if (explicitAuth || explicitTenant) {
      // Explicit credentials are kept exactly as given and never mixed with the global session.
      contextConfig._explicitAuth = {
        token: explicitAuth?.replace(/^Bearer\s+/i, "") ?? null,
        tenantId: explicitTenant,
      };
    }
    const { token, tenantId } = useAuthStore.getState();
    if (token && !explicitAuth) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (tenantId && !explicitTenant) {
      headers["X-Tenant-ID"] = tenantId;
    }
  }

  config.headers = headers;

  // Uploads and downloads legitimately take longer than a JSON call; only widen when the caller
  // did not choose a timeout explicitly (axios defaults the instance value onto every config).
  const isLongTransfer =
    config.responseType === "blob" ||
    config.responseType === "arraybuffer" ||
    (typeof FormData !== "undefined" && config.data instanceof FormData);
  if (isLongTransfer && (!config.timeout || config.timeout === DEFAULT_REQUEST_TIMEOUT_MS)) {
    config.timeout = LONG_REQUEST_TIMEOUT_MS;
  }

  return config;
};

const handleAuthFailure = () => {
  // Clear local store; late responses of the ended session must not act again.
  useAuthStore.getState().clear();
  setAuthContext(null);

  if (typeof window === "undefined") return;

  const pathname = browserLocationAdapter.getPathname();
  const isAuthPage =
    pathname.startsWith("/sign-in") ||
    pathname.startsWith("/sign-up") ||
    pathname.startsWith("/login") ||
    pathname.startsWith("/register");
  const isDemoRoute = env.APP_MODE === "demo" && isExplicitDemoRoute(pathname);

  if (isAuthPage || isDemoRoute) {
    authRedirectInFlight = false;
    return;
  }

  if (authRedirectInFlight) {
    return;
  }

  authRedirectInFlight = true;
  showToast(SESSION_EXPIRED_MESSAGE);
  browserLocationAdapter.redirectToSignIn();
};

export const resetAuthFailureStateForTests = () => {
  authRedirectInFlight = false;
};

export const setBrowserLocationAdapterForTests = (
  adapter: BrowserLocationAdapter | null,
) => {
  browserLocationAdapter = adapter ?? defaultBrowserLocationAdapter;
};

/**
 * `requestKey` is the auth context the failing request was sent under. When given and it is no
 * longer the current one, the response belongs to a session that is gone: ignore it entirely so
 * a late 401/403 can neither sign out nor toast over the new session.
 */
export const handleAuthErrorStatus = (status: number | undefined, requestKey?: string) => {
  if (requestKey !== undefined && requestKey !== getAuthContextKey()) {
    return;
  }

  if (status === 401) {
    handleAuthFailure();
  }

  if (status === 403) {
    showToast("Acceso denegado");
  }
};

export function normalizeGeneratedApiUrl(
  url: AxiosRequestConfig["url"],
): AxiosRequestConfig["url"] {
  if (typeof url !== "string") {
    return url;
  }

  // apiClient.baseURL ("/api") is the SINGLE authoritative owner of the API prefix. Generated
  // clients emit either "/api/v1/..." or the coherence-scoped "/api/coherence/..."; strip a
  // leading "/api" (optionally followed by "/v1") so the prefix is applied exactly once. The
  // previous regex matched only "/api/v1", so "/api/coherence/..." was left intact and doubled
  // to "/api/api/coherence/...".
  const normalizedUrl = url.replace(/^\/?api(?:\/v1)?(?=\/|$)/, "");
  return normalizedUrl.length > 0 ? normalizedUrl : "/";
}

apiClient.interceptors.request.use(attachAuthToken);

apiClient.interceptors.response.use(
  (response: AxiosResponse) => response,
  async (error: AxiosError) => {
    const status = error.response?.status;
    const original = error.config as ContextConfig | undefined;
    // Unstamped configs only occur outside the real request pipeline; treat them as current.
    const requestKey = original?._authContextKey ?? getAuthContextKey();

    // The identity changed while the request was in flight (org switch, logout/login): its
    // response is for a session that no longer exists. No replay, no sign-out, no toast.
    if ((status === 401 || status === 403) && requestKey !== getAuthContextKey()) {
      return Promise.reject(new AuthContextChangedError());
    }

    // A 401 is usually just an expired 60 s Clerk token (background tabs throttle the refresh
    // timer). Mint a fresh token for THIS request's context and replay it ONCE; only a second
    // failure means the session is really gone.
    if (status === 401 && original && !original._authRetried && !original._explicitAuth) {
      original._authRetried = true;
      const outcome = await refreshAuthToken(requestKey);
      if (outcome.kind === "stale") {
        return Promise.reject(new AuthContextChangedError());
      }
      if (outcome.kind === "ok") {
        original.headers = original.headers ?? ({} as ContextConfig["headers"]);
        original.headers.Authorization = `Bearer ${outcome.token}`;
        return apiClient.request(original);
      }
    }

    // A failing request with explicit credentials may only sign the user out if those credentials
    // are provably the current session's own.
    if (
      original?._explicitAuth &&
      !explicitCredentialsMatchSession(original._explicitAuth, useAuthStore.getState())
    ) {
      return Promise.reject(error);
    }

    handleAuthErrorStatus(status, requestKey);

    return Promise.reject(error);
  },
);
