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

function ScopedPdfSource({
  url, orgId, getToken, children,
}: Props & { orgId: string | null | undefined; getToken: GetToken }) {
  const [source, setSource] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const latestGetToken = useRef(getToken);

  useEffect(() => {
    latestGetToken.current = getToken;
  }, [getToken]);

  useEffect(() => {
    const controller = new AbortController();
    let localUrl: string | null = null;
    setSource(null);
    setFailed(false);
    void (async () => {
      try {
        const target = downloadUrl(url);
        const token = orgId
          ? await latestGetToken.current({ organizationId: orgId, skipCache: true })
          : await latestGetToken.current({ skipCache: true });
        if (controller.signal.aborted) return;
        if (!token) throw new Error("Missing session");
        const response = await fetch(target, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          credentials: "same-origin",
          redirect: "error",
          signal: controller.signal,
        });
        if (response.status !== 200) throw new Error("PDF download refused");
        const blob = await response.blob();
        if (controller.signal.aborted) return;
        if (!blob.size || !/^(application\/pdf|application\/octet-stream)(;|$)/i.test(blob.type)) {
          throw new Error("Invalid PDF response");
        }
        localUrl = URL.createObjectURL(blob);
        setSource(localUrl);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    })();
    return () => {
      controller.abort();
      if (localUrl) URL.revokeObjectURL(localUrl);
    };
  }, [url, orgId, attempt]);

  if (failed) {
    return (
      <div role="alert" className="p-6 text-sm text-destructive">
        No se pudo cargar el documento o no tienes permiso para verlo.
        <button type="button" className="ml-2 underline" onClick={() => setAttempt((n) => n + 1)}>
          Reintentar
        </button>
      </div>
    );
  }
  return source ? children(source) : <p role="status">Cargando el documento…</p>;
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
