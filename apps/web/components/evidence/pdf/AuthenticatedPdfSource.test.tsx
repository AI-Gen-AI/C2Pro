import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthenticatedPdfSource, PDF_STALL_TIMEOUT_MS, clearPdfCache } from "./AuthenticatedPdfSource";
import { env } from "@/config/env";
import { useAuthStore } from "@/stores/auth";

const auth = vi.hoisted(() => ({
  isLoaded: true, isSignedIn: true, userId: "user-a", sessionId: "session-a",
  orgId: "org-a", orgRole: "org:member", getToken: vi.fn(),
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));
vi.mock("@/config/env", () => ({ env: { API_BASE_URL: "/api" } }));

const directBase = vi.hoisted(() => ({ resolve: vi.fn() }));
vi.mock("@/lib/api/direct-backend", () => ({
  resolveDirectBackendBaseUrl: directBase.resolve,
}));

const fetchPdf = vi.fn();
const createUrl = vi.fn();
const revokeUrl = vi.fn();
const url = "/api/documents/synthetic/download?revision_id=r1";
function viewer(sourceUrl = url) {
  return <AuthenticatedPdfSource url={sourceUrl}>{(source) => <div data-testid="source">{source}</div>}</AuthenticatedPdfSource>;
}
beforeEach(() => {
  Object.assign(auth, {isLoaded:true, isSignedIn:true, userId:"user-a", sessionId:"session-a", orgId:"org-a", orgRole:"org:member"});
  auth.getToken.mockReset().mockResolvedValue("fresh-synthetic-token");
  fetchPdf.mockReset().mockImplementation(async () => ({status:200, blob:async()=>new Blob(["%PDF-1.7 synthetic"],{type:"application/pdf"})}));
  createUrl.mockReset().mockImplementation(() => "blob:local-" + createUrl.mock.calls.length);
  revokeUrl.mockReset();
  vi.stubGlobal("fetch", fetchPdf);
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {createObjectURL:createUrl, revokeObjectURL:revokeUrl}));
  directBase.resolve.mockReset().mockResolvedValue("/api");
  useAuthStore.getState().setAuth({token:"initial",tenantId:"tenant-a"});
});
afterEach(() => {cleanup();clearPdfCache();useAuthStore.getState().clear();vi.unstubAllGlobals();});
describe("viewer-scoped authenticated PDF", () => {
  it("downloads once for three token rotations, using a fresh credential", async () => {
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(auth.getToken).toHaveBeenCalledWith({organizationId:"org-a",skipCache:true});
    expect(fetchPdf.mock.calls[0][1].headers.Authorization).toBe("Bearer fresh-synthetic-token");
    for (const token of ["rotated1","rotated2","rotated3"]) {
      act(()=>useAuthStore.getState().setAuth({token,tenantId:"tenant-a"}));
    }
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(createUrl).toHaveBeenCalledTimes(1);
  });
  it("revokes the old source on revision, identity, tenant and logout", async () => {
    const view=render(viewer());
    await screen.findByTestId("source");
    view.rerender(viewer(url.replace("r1","r2")));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(2));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-1");
    auth.sessionId="session-b";
    auth.userId="user-b";
    view.rerender(viewer(url.replace("r1","r2")));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(3));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-2");
    act(()=>useAuthStore.getState().setAuth({token:"new",tenantId:"tenant-b"}));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(4));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-3");
    act(()=>useAuthStore.getState().clear());
    expect(screen.queryByTestId("source")).toBeNull();
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-4");
    expect(fetchPdf).toHaveBeenCalledTimes(4);
  });
  it.each([401,403])("fails closed on HTTP %s, no PDF source", async (status) => {
    fetchPdf.mockResolvedValueOnce({status});
    render(viewer());
    await screen.findByRole("alert");
    expect(createUrl).not.toHaveBeenCalled();
    expect(screen.queryByTestId("source")).toBeNull();
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("Reintentar"));
    await screen.findByTestId("source");
    expect(auth.getToken).toHaveBeenCalledTimes(2);
  });
  it("refuses to forward credentials to an external URL", async () => {
    render(viewer("https://example.invalid/api/documents/synthetic/download"));
    await screen.findByRole("alert");
    expect(fetchPdf).not.toHaveBeenCalled();
    expect(auth.getToken).not.toHaveBeenCalled();
  });
  it("does not expose late bytes after logout", async () => {
    let finish!: (value:unknown)=>void;
    fetchPdf.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
    render(viewer());
    await waitFor(()=>expect(fetchPdf).toHaveBeenCalledTimes(1));
    act(()=>useAuthStore.getState().clear());
    await act(async()=>finish({status:200,blob:async()=>new Blob(["synthetic"],{type:"application/pdf"})}));
    expect(screen.queryByTestId("source")).toBeNull();
    expect(createUrl).not.toHaveBeenCalled();
    expect(fetchPdf.mock.calls[0][1].signal.aborted).toBe(true);
  });
  it("reads a streamed body in chunks and shows the downloaded size while it runs", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const chunk = new Uint8Array(3 * 1024 * 1024);
    let sent = 0;
    const body = new ReadableStream<Uint8Array>({
      async pull(controller) {
        if (sent === 0) { sent = 1; controller.enqueue(chunk); return; }
        await gate;
        controller.enqueue(new Uint8Array([37, 80, 68, 70]));
        controller.close();
      },
    });
    fetchPdf.mockResolvedValueOnce(new Response(body, { status: 200, headers: { "content-type": "application/pdf" } }));
    render(viewer());
    expect(await screen.findByTestId("pdf-downloading")).toHaveTextContent("Cargando el documento…");
    await waitFor(() => expect(screen.getByTestId("pdf-downloading")).toHaveTextContent("3 MB descargados"));
    release();
    await screen.findByTestId("source");
    expect(createUrl).toHaveBeenCalledTimes(1);
  });

  it("gives up with a clear Spanish error when nothing arrives, and offers to open the PDF in a new tab", async () => {
    vi.useFakeTimers();
    try {
      fetchPdf.mockImplementationOnce((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
        init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      }));
      render(viewer());
      await act(async () => { await vi.advanceTimersByTimeAsync(PDF_STALL_TIMEOUT_MS + 100); });
      expect(screen.getByTestId("pdf-download-failed")).toHaveTextContent("tarda demasiado en descargarse");
      const link = screen.getByTestId("pdf-open-new-tab");
      expect(link).toHaveTextContent("Abrir el PDF en una pestaña nueva");
      expect(link).toHaveAttribute("href", url);
      expect(link).toHaveAttribute("target", "_blank");
      expect(screen.queryByTestId("source")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("offers the new-tab fallback while a slow download is still running", async () => {
    vi.useFakeTimers();
    try {
      fetchPdf.mockImplementationOnce(() => new Promise(() => undefined));
      render(viewer());
      await act(async () => { await vi.advanceTimersByTimeAsync(16_000); });
      expect(screen.getByTestId("pdf-downloading")).toHaveTextContent("Es un archivo grande");
      expect(screen.getByTestId("pdf-open-new-tab")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("the failure alert also offers the new-tab fallback", async () => {
    fetchPdf.mockResolvedValueOnce({ status: 500 });
    render(viewer());
    await screen.findByRole("alert");
    expect(screen.getByTestId("pdf-open-new-tab")).toBeInTheDocument();
  });
  it("F6: remounts and tab switches reuse the cached document (one download, one object URL)", async () => {
    const first = render(viewer());
    await screen.findByTestId("source");
    first.unmount();
    render(viewer());
    await screen.findByTestId("source");
    render(viewer());
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(revokeUrl).not.toHaveBeenCalled();
  });
  it("reads the PDF straight from the backend when an absolute API base is known", async () => {
    directBase.resolve.mockResolvedValue("https://api.pilot.example.com/api/v1");
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(fetchPdf.mock.calls[0][0]).toBe(
      "https://api.pilot.example.com/api/v1/documents/synthetic/download?revision_id=r1",
    );
  });
  it("falls back to the same-origin proxy when the backend refuses the direct call", async () => {
    directBase.resolve.mockResolvedValue("https://api.pilot.example.com/api/v1");
    fetchPdf
      .mockImplementationOnce(async () => { throw new TypeError("Failed to fetch"); })
      .mockImplementationOnce(async () => ({status:200, blob:async()=>new Blob(["%PDF-1.7 synthetic"],{type:"application/pdf"})}));
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(2);
    expect(fetchPdf.mock.calls[0][0]).toBe(
      "https://api.pilot.example.com/api/v1/documents/synthetic/download?revision_id=r1",
    );
    expect(fetchPdf.mock.calls[1][0]).toBe(new URL(url, window.location.origin).href);
    expect(createUrl).toHaveBeenCalledTimes(1);
  });
  it("no repite la petición al proxy cuando ya se usó como recuperación", async () => {
    directBase.resolve.mockResolvedValue("https://api.pilot.example.com/api/v1");
    fetchPdf
      .mockImplementationOnce(async () => { throw new TypeError("Failed to fetch"); })
      .mockImplementationOnce(async () => ({status:403}));
    render(viewer());
    await screen.findByRole("alert");
    // Dos peticiones en total: la directa y un solo reintento por el proxy. Nunca tres.
    expect(fetchPdf).toHaveBeenCalledTimes(2);
    expect(fetchPdf.mock.calls[1][0]).toBe(new URL(url, window.location.origin).href);
  });

  it("un error HTTP del destino directo reintenta una sola vez por el proxy", async () => {
    directBase.resolve.mockResolvedValue("https://api.pilot.example.com/api/v1");
    fetchPdf
      .mockImplementationOnce(async () => ({status:403}))
      .mockImplementationOnce(async () => ({status:200, blob:async()=>new Blob(["%PDF-1.7 synthetic"],{type:"application/pdf"})}));
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(2);
    expect(fetchPdf.mock.calls[1][0]).toBe(new URL(url, window.location.origin).href);
  });

  it("con la API en otro origen y una respuesta distinta de 200 hace una sola petición", async () => {
    // La API configurada es absoluta y de otro origen: la descarga no pasa por el proxy de Vercel,
    // así que no hay destino alternativo al que reintentar. Un 500 se queda en un solo intento.
    const external = "https://api.pilot.example.com/api/v1";
    // El objeto de configuración es de solo lectura para el resto del código; aquí se cambia a
    // propósito y se restaura al final de la prueba.
    const mutableEnv = env as unknown as { API_BASE_URL: string };
    const previous = mutableEnv.API_BASE_URL;
    mutableEnv.API_BASE_URL = external;
    directBase.resolve.mockResolvedValue(external);
    const absolute = external + "/documents/synthetic/download?revision_id=r1";
    fetchPdf.mockImplementationOnce(async () => ({status:500}));
    try {
      render(viewer(absolute));
      await screen.findByRole("alert");
      expect(fetchPdf).toHaveBeenCalledTimes(1);
      expect(fetchPdf.mock.calls[0][0]).toBe(absolute);
    } finally {
      mutableEnv.API_BASE_URL = previous;
    }
  });

  it("sin destino alternativo no duplica la petición", async () => {
    // Sin base absoluta no hay destino directo: una sola petición, y un error HTTP no se reintenta.
    directBase.resolve.mockResolvedValue("/api");
    fetchPdf.mockImplementationOnce(async () => ({status:403}));
    render(viewer());
    await screen.findByRole("alert");
    expect(fetchPdf).toHaveBeenCalledTimes(1);
  });

  it("F6: clearPdfCache (project change) revokes the object URL and the next view downloads again", async () => {
    const view = render(viewer());
    await screen.findByTestId("source");
    view.unmount();
    clearPdfCache();
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-1");
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(2);
  });
});
