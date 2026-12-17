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
  hasAuthTokenRefresher,
  isRequestTimeoutError,
  refreshAuthToken,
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

const attachAuthToken = (config: InternalAxiosRequestConfig) => {
  const { token, tenantId } = useAuthStore.getState();
  const headers = config.headers ?? {};

  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (tenantId) {
    headers["X-Tenant-ID"] = tenantId;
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
  // Clear local store
  useAuthStore.getState().clear();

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

export const handleAuthErrorStatus = (status: number | undefined) => {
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

type RetriableConfig = InternalAxiosRequestConfig & { _authRetried?: boolean };

apiClient.interceptors.response.use(
  (response: AxiosResponse) => response,
  async (error: AxiosError) => {
    const status = error.response?.status;
    const original = error.config as RetriableConfig | undefined;

    // A 401 is usually just an expired 60 s Clerk token (background tabs throttle the refresh
    // timer). Mint a fresh token and replay the request ONCE; only a second failure means the
    // session is really gone.
    if (status === 401 && original && !original._authRetried && hasAuthTokenRefresher()) {
      original._authRetried = true;
      const freshToken = await refreshAuthToken();
      if (freshToken) {
        original.headers = original.headers ?? ({} as RetriableConfig["headers"]);
        original.headers.Authorization = `Bearer ${freshToken}`;
        return apiClient.request(original);
      }
    }

    handleAuthErrorStatus(status);

    return Promise.reject(error);
  },
);
