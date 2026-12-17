/**
 * Test Suite ID: TASK-021
 * Purpose: build-safe fetch helpers for frontend page data loading.
 */

import { handleAuthErrorStatus } from "@/lib/api/client";
import {
  DEFAULT_REQUEST_TIMEOUT_MS,
  REQUEST_TIMEOUT_MESSAGE,
  refreshAuthToken,
} from "@/lib/api/auth-refresh";
import { useAuthStore } from "@/stores/auth";

type ApiScope = "default" | "coherence";

type ApiRequestOptions = RequestInit & {
  server?: boolean;
  scope?: ApiScope;
};

const DEFAULT_BACKEND_BASE_URL =
  process.env.BACKEND_URL ??
  process.env.NEXT_PUBLIC_API_URL ??
  "http://localhost:8000/api/v1";

function trimTrailingSlash(value: string): string {
  return value.replace(/\/+$/, "");
}

function normalizeBackendBaseUrl(): string {
  if (DEFAULT_BACKEND_BASE_URL.startsWith("/")) {
    return "http://localhost:8000/api/v1";
  }

  return trimTrailingSlash(DEFAULT_BACKEND_BASE_URL);
}

function buildApiUrl(
  path: string,
  { server = false, scope = "default" }: Pick<ApiRequestOptions, "server" | "scope">,
): string {
  const normalizedPath = path.replace(/^\/+/, "");
  const prefix = scope === "coherence" ? "/api/coherence" : "/api/v1";

  if (!server) {
    return `${prefix}/${normalizedPath}`;
  }

  const backendBaseUrl = normalizeBackendBaseUrl()
    .replace(/\/api\/v1\/?$/, "")
    .replace(/\/+$/, "");
  const backendPrefix = scope === "coherence" ? "/api/v1/coherence" : "/api/v1";

  return `${backendBaseUrl}${backendPrefix}/${normalizedPath}`;
}

function buildBrowserAuthHeaders(headersInit: HeadersInit | undefined): HeadersInit | undefined {
  const { token, tenantId } = useAuthStore.getState();
  const headers = new Headers(headersInit);

  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  if (tenantId) {
    headers.set("X-Tenant-ID", tenantId);
  }

  return headers.entries().next().done ? undefined : Object.fromEntries(headers.entries());
}

/** HTTP failure from the backend; `status` lets callers tell "no session" (401) from other errors. */
export class ApiRequestError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

async function parseError(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: string; error?: string };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
    if (typeof payload.error === "string" && payload.error.trim()) {
      return payload.error;
    }
  } catch {
    // Ignore non-JSON error bodies and fall back to status text.
  }

  return response.statusText || "Request failed";
}

/** Error raised when a request exceeds its timeout. Carries a Spanish, user-facing message. */
export class RequestTimeoutError extends Error {
  readonly code = "ETIMEDOUT";
  constructor() {
    super(REQUEST_TIMEOUT_MESSAGE);
    this.name = "RequestTimeoutError";
  }
}

async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController();
  const callerSignal = init.signal;
  let timedOut = false;
  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort();
    else callerSignal.addEventListener("abort", onCallerAbort, { once: true });
  }
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (error) {
    if (timedOut) throw new RequestTimeoutError();
    throw error;
  } finally {
    clearTimeout(timer);
    callerSignal?.removeEventListener("abort", onCallerAbort);
  }
}

export async function fetchApiJson<T>(
  path: string,
  options?: ApiRequestOptions,
): Promise<T> {
  const { server, scope, headers, ...init } = options ?? {};
  const requestInit: RequestInit = { ...init };

  if (!server) {
    const mergedHeaders = buildBrowserAuthHeaders(headers);
    if (mergedHeaders) {
      requestInit.headers = mergedHeaders;
    }
  } else if (headers) {
    requestInit.headers = headers;
  }

  const url = buildApiUrl(path, { server, scope });
  let response = await fetchWithTimeout(url, requestInit, DEFAULT_REQUEST_TIMEOUT_MS);

  // Expired Clerk token: refresh once and replay before treating the session as lost.
  if (response.status === 401 && !server) {
    const freshToken = await refreshAuthToken();
    if (freshToken) {
      response = await fetchWithTimeout(
        url,
        { ...requestInit, headers: buildBrowserAuthHeaders(headers) },
        DEFAULT_REQUEST_TIMEOUT_MS,
      );
    }
  }

  if (!response.ok) {
    if (!server) {
      handleAuthErrorStatus(response.status);
    }
    throw new ApiRequestError(await parseError(response), response.status);
  }

  return (await response.json()) as T;
}
