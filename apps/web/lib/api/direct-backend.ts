import { env } from "@/config/env";

/**
 * Absolute base URL of the backend API, for flows that must not go through the
 * Next `/api` proxy. Vercel caps a serverless request body at ~4.5 MB, and every
 * proxied response pays its bytes twice: once from the backend to the function
 * (Fast Origin Transfer) and once from Vercel to the browser.
 *
 * Returns the configured relative base (`/api`) when no absolute URL exists, so
 * callers can fall back to the same-origin proxy.
 */
export async function resolveDirectBackendBaseUrl(): Promise<string> {
  if (/^https?:\/\//i.test(env.API_BASE_URL)) {
    return env.API_BASE_URL;
  }

  try {
    const res = await fetch("/api/runtime/backend-url", { cache: "no-store" });
    if (res.ok) {
      const data = (await res.json()) as { apiBaseUrl?: string | null };
      if (data.apiBaseUrl && /^https?:\/\//i.test(data.apiBaseUrl)) {
        return data.apiBaseUrl;
      }
    }
  } catch {
    // Network/parse failure: keep the proxy.
  }

  return env.API_BASE_URL;
}
