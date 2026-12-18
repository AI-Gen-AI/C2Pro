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

/**
 * Identity under which the credentials currently in the auth store were issued. Every request
 * captures its key at send time; a 401 is only replayed (or allowed to sign the user out) while
 * the key is still the current one, so a late response can never act under another identity.
 */
export interface AuthContext {
  userId: string | null;
  sessionId: string | null;
  orgId: string | null;
  tenantId: string | null;
}

const NO_CONTEXT = "none";
let currentKey = NO_CONTEXT;
/** Bumped whenever the context changes or the refresher is swapped; scopes in-flight refreshes. */
let generation = 0;
let tokenRefresher: TokenRefresher | null = null;
const inFlight = new Map<string, Promise<RefreshOutcome>>();

export const authContextKey = (context: AuthContext): string =>
  JSON.stringify([context.userId, context.sessionId, context.orgId, context.tenantId]);

/** AuthSync commits the context together with the token it just wrote to the store (null = signed out). */
export const setAuthContext = (context: AuthContext | null) => {
  const next = context ? authContextKey(context) : NO_CONTEXT;
  if (next !== currentKey) {
    currentKey = next;
    generation += 1;
  }
};

export const getAuthContextKey = (): string => currentKey;

/** AuthSync registers how to mint a fresh Clerk token (`getToken({ skipCache: true })`). */
export const setAuthTokenRefresher = (refresher: TokenRefresher | null) => {
  tokenRefresher = refresher;
  generation += 1;
};

export const hasAuthTokenRefresher = (): boolean => tokenRefresher !== null;

/** Raised instead of replaying or signing out when the identity changed under a request. */
export class AuthContextChangedError extends Error {
  readonly code = "ERR_AUTH_CONTEXT_CHANGED";
  constructor() {
    super("La sesión ha cambiado; la petición se ha cancelado.");
    this.name = "AuthContextChangedError";
  }
}

export const isAuthContextChangedError = (error: unknown): boolean =>
  typeof error === "object" &&
  error !== null &&
  (error as { code?: string }).code === "ERR_AUTH_CONTEXT_CHANGED";

export type RefreshOutcome =
  | { kind: "ok"; token: string }
  | { kind: "failed" }
  | { kind: "stale" };

/**
 * Forces a fresh token for the context a request was SENT under.
 *  - `stale`: the context changed before or during the refresh; the caller must neither replay
 *    nor sign out.
 *  - `failed`: same context, but no token could be minted; the session is really gone.
 * Concurrent callers in the same context + generation share ONE refresh. In-flight promises are
 * keyed by context+generation and only remove their own entry, so an older refresh finishing
 * late can never clear (or feed) a newer one.
 */
export const refreshAuthToken = (
  requestKey: string = currentKey,
): Promise<RefreshOutcome> => {
  if (requestKey !== currentKey) return Promise.resolve({ kind: "stale" });
  if (!tokenRefresher) return Promise.resolve({ kind: "failed" });

  const startedGeneration = generation;
  const flightKey = `${requestKey}#${startedGeneration}`;
  const existing = inFlight.get(flightKey);
  if (existing) return existing;

  const refresher = tokenRefresher;
  const promise: Promise<RefreshOutcome> = refresher()
    .catch(() => null)
    .then((token): RefreshOutcome => {
      if (requestKey !== currentKey || startedGeneration !== generation) {
        return { kind: "stale" };
      }
      return token ? { kind: "ok", token } : { kind: "failed" };
    })
    .finally(() => {
      if (inFlight.get(flightKey) === promise) inFlight.delete(flightKey);
    });
  inFlight.set(flightKey, promise);
  return promise;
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

/**
 * Explicit credentials (caller-supplied token and/or tenant) are not bound to the global auth
 * context the request key was taken from. They are never refreshed or replayed. A 401 may sign the
 * user out only when each explicit value is provably the current session's own.
 */
export const explicitCredentialsMatchSession = (
  explicit: { token?: string | null; tenantId?: string | null },
  session: { token: string | null; tenantId: string | null },
): boolean =>
  (explicit.token == null || explicit.token === session.token) &&
  (explicit.tenantId == null || explicit.tenantId === session.tenantId);
