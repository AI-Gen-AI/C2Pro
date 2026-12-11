"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { env } from "@/config/env";
import { useAuthStore } from "@/stores/auth";

type Props = {
  url: string;
  children: (source: string) => ReactNode;
};

// Only forward a bearer to the configured API's document-download endpoint.
function downloadUrl(url: string): string {
  const target = new URL(url, window.location.origin);
  const base = new URL(env.API_BASE_URL, window.location.origin);
  const prefix = base.pathname.replace(/\/$/, "");
  const path = target.pathname.slice(prefix.length);
  if (
    target.origin !== base.origin ||
    target.username || target.password ||
    !target.pathname.startsWith(prefix + "/") ||
    !/^\/documents\/[^/]+\/download$/.test(path)
  ) {
    throw new Error("Invalid PDF download URL");
  }
  return target.href;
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

function ScopedPdfSource({
  url, orgId, getToken, children,
}: Props & { orgId: string | null | undefined; getToken: GetToken }) {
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
    const controller = new AbortController();
    let localUrl: string | null = null;
    let stall: ReturnType<typeof setTimeout> | null = null;
    const fail = (kind: "timeout") => {
      setFailure(kind);
      controller.abort();
    };
    const touch = () => {
      if (stall) clearTimeout(stall);
      stall = setTimeout(() => fail("timeout"), PDF_STALL_TIMEOUT_MS);
    };
    const total = setTimeout(() => fail("timeout"), PDF_TOTAL_TIMEOUT_MS);
    const slowTimer = setTimeout(() => setSlow(true), SLOW_NOTICE_MS);
    setSource(null);
    setFailure(null);
    setBytes(0);
    setSlow(false);
    touch();
    void (async () => {
      try {
        const target = downloadUrl(url);
        const token = orgId
          ? await latestGetToken.current({ organizationId: orgId, skipCache: true })
          : await latestGetToken.current({ skipCache: true });
        if (controller.signal.aborted) return;
        if (!token) throw new Error("Missing session");
        touch();
        const response = await fetch(target, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          credentials: "same-origin",
          redirect: "error",
          signal: controller.signal,
        });
        if (response.status !== 200) throw new Error("PDF download refused");
        touch();
        const blob = await readBody(response, controller.signal, setBytes, touch);
        if (controller.signal.aborted) return;
        if (!blob.size || !/^(application\/pdf|application\/octet-stream)(;|$)/i.test(blob.type)) {
          throw new Error("Invalid PDF response");
        }
        localUrl = URL.createObjectURL(blob);
        setSource(localUrl);
      } catch {
        if (!controller.signal.aborted) setFailure("error");
      } finally {
        if (stall) clearTimeout(stall);
        clearTimeout(total);
        clearTimeout(slowTimer);
      }
    })();
    return () => {
      controller.abort();
      if (stall) clearTimeout(stall);
      clearTimeout(total);
      clearTimeout(slowTimer);
      if (localUrl) URL.revokeObjectURL(localUrl);
    };
  }, [url, orgId, attempt]);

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

  if (!isLoaded || !isSignedIn || !userId || !sessionId || !hasToken) {
    return <p role="status">Documento no disponible sin una sesión autorizada.</p>;
  }

  return (
    <ScopedPdfSource
      key={JSON.stringify([userId, sessionId, orgId, orgRole, tenantId, url])}
      url={url}
      orgId={orgId}
      getToken={getToken}
    >
      {children}
    </ScopedPdfSource>
  );
}
