/**
 * Request-resilience primitives shared by every browser HTTP path (axios `apiClient`,
 * `fetchApiJson`, document upload). Deliberately dependency-free so it can be imported anywhere
 * without pulling in the axios client (and without breaking tests that mock that client).
 */

/** Default per-request timeout. A hung backend must surface as an error, never an endless spinner. */
export const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
/**
 * Timeout for uploads and file downloads (blob/FormData). Mirrors PDF_TOTAL_TIMEOUT_MS in
 * components/evidence/pdf/AuthenticatedPdfSource.tsx so a large file is not cut at 30 s.
 */
export const LONG_REQUEST_TIMEOUT_MS = 300_000;

export const SESSION_EXPIRED_MESSAGE =
  "Tu sesión ha caducado. Vuelve a iniciar sesión.";
export const REQUEST_TIMEOUT_MESSAGE =
  "El servidor tarda en responder; inténtalo de nuevo.";

type TokenRefresher = () => Promise<string | null>;

let tokenRefresher: TokenRefresher | null = null;
let refreshInFlight: Promise<string | null> | null = null;

/** AuthSync registers how to mint a fresh Clerk token (`getToken({ skipCache: true })`). */
export const setAuthTokenRefresher = (refresher: TokenRefresher | null) => {
  tokenRefresher = refresher;
  refreshInFlight = null;
};

export const hasAuthTokenRefresher = (): boolean => tokenRefresher !== null;

/**
 * Forces a fresh token. Concurrent callers (several 401s landing together) share ONE refresh so
 * Clerk is not hit once per failed request. Resolves `null` when no refresher is registered or
 * the refresh fails; callers then fall back to the sign-in redirect.
 */
export const refreshAuthToken = (): Promise<string | null> => {
  if (!tokenRefresher) return Promise.resolve(null);
  if (!refreshInFlight) {
    refreshInFlight = tokenRefresher()
      .catch(() => null)
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
};

/** True when an error is a request timeout (axios ECONNABORTED/ETIMEDOUT or our fetch timeout). */
export const isRequestTimeoutError = (error: unknown): boolean => {
  if (typeof error !== "object" || error === null) return false;
  const { code, name } = error as { code?: string; name?: string };
  return (
    code === "ECONNABORTED" ||
    code === "ETIMEDOUT" ||
    name === "RequestTimeoutError" ||
    name === "TimeoutError"
  );
};
