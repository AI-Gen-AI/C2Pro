import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const fetchMock = vi.fn();
const getTokenMock = vi.hoisted(() => vi.fn());

vi.mock("@clerk/nextjs/server", () => ({
  auth: vi.fn(async () => ({ getToken: getTokenMock })),
}));

let GET: typeof import("./route").GET;
let buildBackendUrl: typeof import("./route-utils").buildBackendUrl;

describe("API proxy coherence routing", () => {
  beforeEach(async () => {
    // route-utils resolves the server-only backend URL during module import.
    vi.stubEnv("BACKEND_URL", "http://localhost:8000/api/v1");
    vi.stubGlobal("fetch", fetchMock);
    getTokenMock.mockReset();
    getTokenMock.mockResolvedValue(null);
    vi.resetModules();

    ({ GET } = await import("./route"));
    ({ buildBackendUrl } = await import("./route-utils"));
  });

  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("routes coherence paths to canonical backend namespace", () => {
    const request = new NextRequest(
      "http://localhost:3000/api/coherence/dashboard/proj-1?foo=bar",
    );

    const url = buildBackendUrl("coherence/dashboard/proj-1", request);

    expect(url).toBe(
      "http://localhost:8000/api/v1/coherence/dashboard/proj-1?foo=bar",
    );
  });

  it("routes /api/coherence/... paths (Orval legacy) to canonical backend namespace", () => {
    const request = new NextRequest(
      "http://localhost:3000/api/api/coherence/dashboard/proj-1",
    );

    const url = buildBackendUrl("api/coherence/dashboard/proj-1", request);

    expect(url).toBe("http://localhost:8000/api/v1/coherence/dashboard/proj-1");
  });

  it("keeps regular API paths on the standard v1 namespace", () => {
    const request = new NextRequest(
      "http://localhost:3000/api/projects/proj-1",
    );

    const url = buildBackendUrl("projects/proj-1", request);

    expect(url).toBe("http://localhost:8000/api/v1/projects/proj-1");
  });

  it("normalizes generated /api/v1/... proxy paths without duplicating the v1 namespace", () => {
    const request = new NextRequest(
      "http://localhost:3000/api/v1/projects?limit=20",
    );

    const url = buildBackendUrl("v1/projects", request);

    expect(url).toBe("http://localhost:8000/api/v1/projects?limit=20");
  });

  it("normalizes legacy /api/api/v1/... proxy paths from generated clients", () => {
    const request = new NextRequest(
      "http://localhost:3000/api/api/v1/projects/proj-1",
    );

    const url = buildBackendUrl("api/v1/projects/proj-1", request);

    expect(url).toBe("http://localhost:8000/api/v1/projects/proj-1");
  });

  it("injects the Clerk bearer server-side for SSE without putting it in the URL", async () => {
    getTokenMock.mockResolvedValue("server-clerk-token");
    fetchMock.mockResolvedValue(
      new Response("event: complete\ndata: {}\n\n", {
        status: 200,
        headers: { "content-type": "text/event-stream" },
      }),
    );

    const request = new NextRequest(
      "http://localhost:3000/api/v1/analysis/projects/proj-1/process/stream",
    );

    const response = await GET(request, {
      params: Promise.resolve({
        proxy: ["v1", "analysis", "projects", "proj-1", "process", "stream"],
      }),
    });

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(
      "http://localhost:8000/api/v1/analysis/projects/proj-1/process/stream",
    );
    expect(url).not.toContain("access_token");
    expect(new Headers(init.headers).get("authorization")).toBe(
      "Bearer server-clerk-token",
    );
  });

  it("does not forward stale compression headers when fetch returns a decoded API body", async () => {
    // Node fetch automatically decompresses upstream content, but can keep the
    // original gzip headers. Forwarding them breaks Chrome with
    // ERR_CONTENT_DECODING_FAILED even though the upstream status is 200.
    const payload = { documents: [{ id: "doc-1" }] };
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: {
          "content-type": "application/json",
          "content-encoding": "gzip",
          "content-length": "16",
          "transfer-encoding": "chunked",
          "cache-control": "no-store",
        },
      }),
    );

    const response = await GET(
      new NextRequest("http://localhost:3000/api/projects/proj-1/documents"),
      { params: Promise.resolve({ proxy: ["projects", "proj-1", "documents"] }) },
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-encoding")).toBeNull();
    expect(response.headers.get("content-length")).toBeNull();
    expect(response.headers.get("transfer-encoding")).toBeNull();
    expect(response.headers.get("content-type")).toBe("application/json");
    expect(response.headers.get("cache-control")).toBe("no-store");
    await expect(response.json()).resolves.toEqual(payload);
  });

  it("preserves backend 401 responses for the frontend auth handler", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "content-type": "application/json" },
      }),
    );

    const request = new NextRequest(
      "http://localhost:3000/api/projects/proj-1",
    );

    const response = await GET(request, {
      params: Promise.resolve({ proxy: ["projects", "proj-1"] }),
    });

    expect(response.status).toBe(401);
    await expect(response.json()).resolves.toEqual({ detail: "Unauthorized" });
  });

  it("streams a large document body through instead of buffering it", async () => {
    // 40 MB upstream that only yields its second half when pulled: a buffering proxy would have to read it all first.
    let pulled = 0;
    const chunk = new Uint8Array(1024 * 1024);
    const upstream = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulled += 1;
        if (pulled > 40) controller.close();
        else controller.enqueue(chunk);
      },
    }, { highWaterMark: 0 });
    fetchMock.mockResolvedValue(new Response(upstream, {
      status: 200, headers: { "content-type": "application/pdf", "content-length": String(40 * 1024 * 1024) },
    }));
    const response = await GET(
      new NextRequest("http://localhost:3000/api/documents/doc-1/download", { headers: { authorization: "Bearer t" } }),
      { params: Promise.resolve({ proxy: ["documents", "doc-1", "download"] }) },
    );
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("application/pdf");
    expect(response.headers.get("content-length")).toBeNull();
    expect(pulled, "the proxy must not have read the body before the client asked for it").toBeLessThan(5);
    expect(response.body).toBeInstanceOf(ReadableStream);
    const reader = (response.body as ReadableStream<Uint8Array>).getReader();
    expect((await reader.read()).value?.length).toBe(1024 * 1024);
    await reader.cancel();
  });

  it("resolves the Clerk session server-side for a PDF opened in a new tab (no Authorization header)", async () => {
    getTokenMock.mockResolvedValue("cookie-session-token");
    fetchMock.mockResolvedValue(new Response("%PDF-1.4", { status: 200, headers: { "content-type": "application/pdf" } }));
    await GET(new NextRequest("http://localhost:3000/api/v1/documents/doc-1/download"),
      { params: Promise.resolve({ proxy: ["v1", "documents", "doc-1", "download"] }) });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/api/v1/documents/doc-1/download");
    expect(new Headers(init.headers).get("authorization")).toBe("Bearer cookie-session-token");
    fetchMock.mockClear();
    await GET(new NextRequest("http://localhost:3000/api/v1/projects/p1/documents"),
      { params: Promise.resolve({ proxy: ["v1", "projects", "p1", "documents"] }) }).catch(() => undefined);
    expect(new Headers((fetchMock.mock.calls[0]?.[1] as RequestInit | undefined)?.headers).get("authorization")).toBeNull();
  });
});
