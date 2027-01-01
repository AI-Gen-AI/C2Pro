"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { env } from "@/config/env";
import { resolveDirectBackendBaseUrl } from "@/lib/api/direct-backend";
import { useAuthStore } from "@/stores/auth";

type Props = {
  url: string;
  children: (source: string) => ReactNode;
};

type DownloadTarget = {
  /** Validated URL to fetch. */
  url: string;
  /** True when the URL is the same-origin `/api` proxy: the bytes would travel through Vercel. */
  proxied: boolean;
};

// Only forward a bearer to the configured API's document-download endpoint.
function downloadTarget(url: string): DownloadTarget {
  const target = new URL(url, window.location.origin);
  const base = new URL(env.API_BASE_URL, window.location.origin);
  const prefix = base.pathname.replace(/\/$/, "");
  const path = target.pathname.slice(prefix.length);
  if (
    target.username || target.password ||
    target.origin !== base.origin ||
    !target.pathname.startsWith(prefix + "/") ||
    !/^\/documents\/[^/]+\/download$/.test(path)
  ) {
    throw new Error("Invalid PDF download URL");
  }
  return { url: target.href, proxied: target.origin === window.location.origin };
}

/**
 * The backend's own URL for the same document, when one is configured.
 *
 * A PDF opened through the Next `/api` proxy pays its bytes twice: backend→Vercel
 * (Fast Origin Transfer) and Vercel→browser. A scanned contract is tens of MB, so a
 * handful of views a day eats the whole monthly transfer allowance. Reading it straight
 * from the backend keeps those bytes off Vercel. Null means "keep using the proxy".
 */
async function directTargetFor(target: DownloadTarget): Promise<string | null> {
  if (!target.proxied) return target.url;
  const base = await resolveDirectBackendBaseUrl();
  if (!/^https?:\/\//i.test(base)) return null;
  const parsed = new URL(target.url);
  const prefix = new URL(env.API_BASE_URL, window.location.origin).pathname.replace(/\/$/, "");
  const direct = new URL(base.replace(/\/+$/, "") + parsed.pathname.slice(prefix.length));
  if (direct.origin !== new URL(base).origin) return null;
  direct.search = parsed.search;
  return direct.href;
}

type GetToken = ReturnType<typeof useAuth>["getToken"];

/** No byte for this long = the transfer is stuck: stop waiting and say so (a 37 MB scan takes seconds, not a minute). */
export const PDF_STALL_TIMEOUT_MS = 45_000;
/** Absolute cap for one download. */
export const PDF_TOTAL_TIMEOUT_MS = 300_000;
/** After this long a still-running download also offers the new-tab fallback. */
const SLOW_NOTICE_MS = 15_000;

/** Reads the body in chunks so the screen can show progress; a response without a stream falls back to blob(). */
async function readBody(
  response: Response, signal: AbortSignal, onProgress: (bytes: number) => void, touch: () => void,
): Promise<Blob> {
  const type = response.headers?.get?.("content-type") ?? "";
  const reader = response.body?.getReader?.();
  if (!reader) return response.blob();
  const parts: Uint8Array[] = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (signal.aborted) {
      void reader.cancel().catch(() => undefined);
      throw new DOMException("Aborted", "AbortError");
    }
    if (done) break;
    parts.push(value);
    received += value.byteLength;
    touch();
    onProgress(received);
  }
  return new Blob(parts as BlobPart[], { type });
}

function megabytes(bytes: number): string {
  return (bytes / (1024 * 1024)).toLocaleString("es-ES", { maximumFractionDigits: 1 });
}

function OpenInNewTab({ url }: Readonly<{ url: string }>) {
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" data-testid="pdf-open-new-tab"
      className="underline">
      Abrir el PDF en una pestaña nueva
    </a>
  );
}

class PdfTimeout extends Error {}

type CacheEntry = {
  scope: string;
  url: string;
  objectUrl: string | null;
  promise: Promise<string>;
  controller: AbortController;
  bytes: number;
  listeners: Set<(bytes: number) => void>;
};

/**
 * One download per document (and revision) per viewer session: clicking another citation, switching tabs or a
 * remount reuses the object URL instead of fetching the PDF again. Keyed by the document's download path; the entry
 * remembers the exact URL (revision) and the viewer scope, so a new revision, user, session or tenant drops it.
 * Viewer-scoped in memory only (never storage); at most two documents are kept.
 */
const MAX_CACHED_DOCUMENTS = 2;
const pdfCache = new Map<string, CacheEntry>();

function evict(key: string) {
  const entry = pdfCache.get(key);
  if (!entry) return;
  pdfCache.delete(key);
  entry.controller.abort();
  if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
}

/** Revokes every cached PDF (logout, project change). */
export function clearPdfCache() {
  for (const key of [...pdfCache.keys()]) evict(key);
}

function startDownload(
  key: string, target: DownloadTarget, scope: string, orgId: string | null | undefined, getToken: () => GetToken,
): CacheEntry {
  const controller = new AbortController();
  const entry: CacheEntry = {
    scope, url: target.url, objectUrl: null, controller, bytes: 0, listeners: new Set(),
    promise: Promise.resolve(""),
  };
  let stall: ReturnType<typeof setTimeout> | null = null;
  let timedOut = false;
  const fail = () => { timedOut = true; controller.abort(); };
  const touch = () => {
    if (stall) clearTimeout(stall);
    stall = setTimeout(fail, PDF_STALL_TIMEOUT_MS);
  };
  const total = setTimeout(fail, PDF_TOTAL_TIMEOUT_MS);
  touch();
  entry.promise = (async () => {
    try {
      const tokenFn = getToken();
      const token = orgId
        ? await tokenFn({ organizationId: orgId, skipCache: true })
        : await tokenFn({ skipCache: true });
      if (controller.signal.aborted) throw timedOut ? new PdfTimeout() : new Error("aborted");
      if (!token) throw new Error("Missing session");
      touch();
      const tenantId = useAuthStore.getState().tenantId;
      const attempt = (href: string) =>
        fetch(href, {
          headers: {
            Authorization: `Bearer ${token}`,
            ...(tenantId ? { "X-Tenant-ID": tenantId } : {}),
          },
          cache: "no-store",
          credentials: "same-origin",
          redirect: "error",
          signal: controller.signal,
        });
      const direct = await directTargetFor(target);
      // La recuperación es el proxy del mismo origen, y solo sirve si es una URL distinta: cuando la
      // API ya es absoluta y de otro origen, `directTargetFor` devuelve la misma URL y reintentar no
      // aporta nada. Se usa como mucho una vez, para que una entrega no acabe en tres peticiones.
      const fallback = direct && direct !== target.url ? target.url : null;
      let usedFallback = false;
      let response: Response;
      try {
        response = await attempt(direct ?? target.url);
      } catch (error) {
        if (!fallback || controller.signal.aborted) throw error;
        // The backend refused the cross-origin call (CORS) or the network failed: the
        // document still has to open, so fall back to the same-origin proxy once.
        usedFallback = true;
        response = await attempt(fallback);
      }
      if (fallback && !usedFallback && response.status !== 200) {
        // The cross-origin call reached the backend but did not return the file (403, 404,
        // a redirect rule): retry once through the proxy before giving up on the document.
        usedFallback = true;
        response = await attempt(fallback);
      }
      if (response.status !== 200) throw new Error("PDF download refused");
      touch();
      const blob = await readBody(response, controller.signal, (bytes) => {
        entry.bytes = bytes;
        entry.listeners.forEach((listener) => listener(bytes));
      }, touch);
      if (controller.signal.aborted) throw timedOut ? new PdfTimeout() : new Error("aborted");
      if (!blob.size || !/^(application\/pdf|application\/octet-stream)(;|$)/i.test(blob.type)) {
        throw new Error("Invalid PDF response");
      }
      if (pdfCache.get(key) !== entry) throw new Error("aborted");
      entry.objectUrl = URL.createObjectURL(blob);
      return entry.objectUrl;
    } catch (error) {
      if (pdfCache.get(key) === entry) pdfCache.delete(key);
      throw timedOut && !(error instanceof PdfTimeout) ? new PdfTimeout() : error;
    } finally {
      if (stall) clearTimeout(stall);
      clearTimeout(total);
    }
  })();
  // A download nobody awaits any more must not raise an unhandled rejection.
  entry.promise.catch(() => undefined);
  return entry;
}

function getPdf(
  target: DownloadTarget, scope: string, orgId: string | null | undefined, getToken: () => GetToken,
): CacheEntry {
  const key = new URL(target.url).origin + new URL(target.url).pathname;
  const existing = pdfCache.get(key);
  if (existing && existing.scope !== scope) clearPdfCache();
  const current = pdfCache.get(key);
  if (current && current.url !== target.url) evict(key);
  const hit = pdfCache.get(key);
  if (hit) {
    pdfCache.delete(key);
    pdfCache.set(key, hit);
    return hit;
  }
  // A different scope may still hold other documents.
  for (const [otherKey, entry] of [...pdfCache]) if (entry.scope !== scope) evict(otherKey);
  const entry = startDownload(key, target, scope, orgId, getToken);
  pdfCache.set(key, entry);
  while (pdfCache.size > MAX_CACHED_DOCUMENTS) evict(pdfCache.keys().next().value as string);
  return entry;
}

function ScopedPdfSource({
  url, orgId, scope, getToken, children,
}: Props & { orgId: string | null | undefined; scope: string; getToken: GetToken }) {
  const [source, setSource] = useState<string | null>(null);
  const [failure, setFailure] = useState<"error" | "timeout" | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [bytes, setBytes] = useState(0);
  const [slow, setSlow] = useState(false);
  const latestGetToken = useRef(getToken);

  useEffect(() => {
    latestGetToken.current = getToken;
  }, [getToken]);

  useEffect(() => {
    let active = true;
    const slowTimer = setTimeout(() => setSlow(true), SLOW_NOTICE_MS);
    setSource(null);
    setFailure(null);
    setBytes(0);
    setSlow(false);
    let entry: CacheEntry | null = null;
    const onProgress = (received: number) => { if (active) setBytes(received); };
    try {
      entry = getPdf(downloadTarget(url), scope, orgId, () => latestGetToken.current);
    } catch {
      setFailure("error");
      return () => { active = false; clearTimeout(slowTimer); };
    }
    entry.listeners.add(onProgress);
    if (entry.bytes) setBytes(entry.bytes);
    entry.promise.then(
      (objectUrl) => { if (active) setSource(objectUrl); },
      (error) => { if (active) setFailure(error instanceof PdfTimeout ? "timeout" : "error"); },
    ).finally(() => clearTimeout(slowTimer));
    return () => {
      active = false;
      entry?.listeners.delete(onProgress);
      clearTimeout(slowTimer);
    };
  }, [url, orgId, scope, attempt]);

  if (failure) {
    return (
      <div role="alert" className="space-y-2 p-6 text-sm text-destructive" data-testid="pdf-download-failed">
        <p>
          {failure === "timeout"
            ? "El documento tarda demasiado en descargarse (es un archivo grande o la conexión está lenta)."
            : "No se pudo cargar el documento o no tienes permiso para verlo."}
        </p>
        <p className="flex flex-wrap items-center gap-4">
          <button type="button" className="underline" onClick={() => setAttempt((n) => n + 1)}>
            Reintentar
          </button>
          <OpenInNewTab url={url} />
        </p>
      </div>
    );
  }
  if (source) return children(source);
  return (
    <div role="status" className="space-y-2 p-6 text-sm" data-testid="pdf-downloading">
      <p>
        Cargando el documento…{bytes > 0 ? ` ${megabytes(bytes)} MB descargados` : ""}
      </p>
      {slow ? (
        <p className="text-muted-foreground">
          Es un archivo grande y puede tardar. <OpenInNewTab url={url} />
        </p>
      ) : null}
    </div>
  );
}

/**
 * Local, viewer-scoped PDF bytes. Never cache in shared/global storage.
 * A new user/session/organization/tenant/revision unmounts and revokes
 * the old source before rendering a new one. Token refresh alone does not.
 */
export function AuthenticatedPdfSource({ url, children }: Props) {
  const { isLoaded, isSignedIn, userId, sessionId, orgId, orgRole, getToken } = useAuth();
  const hasToken = useAuthStore((state) => Boolean(state.token));
  const tenantId = useAuthStore((state) => state.tenantId);

  const authorised = isLoaded && isSignedIn && Boolean(userId) && Boolean(sessionId) && hasToken;
  useEffect(() => {
    if (!authorised) clearPdfCache();
  }, [authorised]);

  if (!authorised) {
    return <p role="status">Documento no disponible sin una sesión autorizada.</p>;
  }

  return (
    <ScopedPdfSource
      key={JSON.stringify([userId, sessionId, orgId, orgRole, tenantId, url])}
      scope={JSON.stringify([userId, sessionId, orgId, orgRole, tenantId])}
      url={url}
      orgId={orgId}
      getToken={getToken}
    >
      {children}
    </ScopedPdfSource>
  );
}
