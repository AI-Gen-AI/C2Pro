/**
 * Read an API response's JSON body at the moment the response arrives.
 *
 * `page.waitForResponse(...)` resolves when the response HEADERS arrive; awaiting `.json()` only after
 * `page.goto(...)` has settled asks the browser for a body it may already have released once the page
 * navigated or re-fetched. That surfaces as `Protocol error (Network.getResponseBody): No resource with
 * given identifier found`, a lost body that says nothing about the backend. Starting the read in the
 * `response` listener, before any navigation can finish, removes most of that race -- but it does not
 * remove all of it: a navigation that lands while the body is still in flight can release it anyway
 * (seen three times on 27/12: #1485, #1519 and integration f046dd40, always on a page reload).
 *
 * Two bounded recoveries, in this order, and no silent success:
 *
 * 1. Retry the same response's body a few times with a short backoff. The body is sometimes released
 *    a moment late, not lost.
 * 2. For an idempotent request (GET/HEAD), read the same URL again through the page's own request
 *    context, which shares the browser context's cookies, so the payload is the one the UI asked for.
 *    A write is never re-issued: duplicating an upload to recover a diagnostic body is worse than the
 *    lost body. When this path is used it is logged as `CAPTURE_JSON_BODY_FALLBACK`.
 *
 * If both fail, the capture fails with `CAPTURE_JSON_BODY_UNREADABLE`, exactly as before. The
 * journey's assertions are untouched: the caller still receives the endpoint's JSON, and the response
 * status and predicate are still the ones that were asserted.
 */
import { test, type Page, type Response } from "@playwright/test";

const BODY_READ_ATTEMPTS = 3;
const BODY_READ_BACKOFF_MS = 150;
const IDEMPOTENT_METHODS = new Set(["GET", "HEAD"]);
/** The API authenticates with a Bearer header from the auth store, not with cookies. */
const REPLAYED_HEADERS = ["authorization", "x-tenant-id"] as const;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function safelyMatches(predicate: (response: Response) => boolean, response: Response): boolean {
  try {
    return predicate(response);
  } catch {
    return false;
  }
}

/** The body is sometimes released a moment after the listener fires, not lost. */
async function readBodyWithRetry<T>(response: Response): Promise<T> {
  let lastError: unknown;
  for (let attempt = 1; attempt <= BODY_READ_ATTEMPTS; attempt += 1) {
    try {
      return (await response.json()) as T;
    } catch (error) {
      lastError = error;
      if (attempt < BODY_READ_ATTEMPTS) {
        await sleep(BODY_READ_BACKOFF_MS * attempt);
      }
    }
  }
  throw lastError;
}

/**
 * Read the same URL again from the page's request context (same cookies, same tenant). Only used for
 * idempotent requests, so it can never duplicate a write.
 */
async function readJsonOutOfBand<T>(page: Page, response: Response): Promise<T> {
  const method = response.request().method().toUpperCase();
  if (!IDEMPOTENT_METHODS.has(method)) {
    throw new Error(`not re-issuing a ${method} to recover its body`);
  }
  // The API takes the caller's identity from the Authorization header (and the tenant from
  // X-Tenant-ID), set by the app's interceptor; it does not authenticate with cookies. Replaying
  // the request without those headers would only produce a 401, so the original request's headers
  // travel with the recovery. Playwright drops the ones that are undefined.
  const original = await response.request().allHeaders();
  const headers: Record<string, string> = {};
  for (const name of REPLAYED_HEADERS) {
    const value = original[name];
    if (typeof value === "string" && value) headers[name] = value;
  }
  const recovered = await page.request.get(response.url(), { headers });
  if (!recovered.ok()) {
    throw new Error(`out-of-band GET answered HTTP ${recovered.status()}`);
  }
  return (await recovered.json()) as T;
}

/** A recovered body must be visible in the report, not only in the console. */
function recordFallback(label: string, detail: string): void {
  const description = `${label}: ${detail}`;
  console.warn(`CAPTURE_JSON_BODY_FALLBACK: ${description}`);
  try {
    test.info().annotations.push({ type: "CAPTURE_JSON_BODY_FALLBACK", description });
  } catch {
    // Called outside a running test: the console line above is the remaining trace.
  }
}

export function captureJsonResponse<T>(
  page: Page,
  predicate: (response: Response) => boolean,
  options: { timeout?: number; label?: string } = {},
): Promise<T> {
  const timeout = options.timeout ?? 60_000;
  const label = options.label ?? "response";
  const captured = new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => {
      page.off("response", onResponse);
      reject(new Error(`CAPTURE_JSON_TIMEOUT: no ${label} within ${timeout} ms`));
    }, timeout);
    const onResponse = (response: Response): void => {
      if (!safelyMatches(predicate, response)) return;
      page.off("response", onResponse);
      clearTimeout(timer);
      void (async () => {
        try {
          resolve(await readBodyWithRetry<T>(response));
          return;
        } catch (error) {
          try {
            const recovered = await readJsonOutOfBand<T>(page, response);
            recordFallback(
              label,
              `HTTP ${response.status()} body read out of band after ${String(error).slice(0, 120)}`,
            );
            resolve(recovered);
            return;
          } catch (fallbackError) {
            reject(
              new Error(
                `CAPTURE_JSON_BODY_UNREADABLE: ${label} (HTTP ${response.status()}): ` +
                  `${String(error).slice(0, 200)}; recovery failed: ${String(fallbackError).slice(0, 120)}`,
              ),
            );
          }
        }
      })();
    };
    page.on("response", onResponse);
  });
  // The caller awaits after navigating; a rejection that lands first must not be reported as unhandled.
  captured.catch(() => undefined);
  return captured;
}
