/**
 * Test Suite ID: TASK-021
 * Service Coverage: shared fetch helper mirrors browser auth headers and auth-failure handling.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthTokenRefresher } from "@/lib/api/auth-refresh";

const handleAuthErrorStatus = vi.fn();
const getState = vi.fn();

vi.mock("@/lib/api/client", () => ({
  handleAuthErrorStatus: (status: number | undefined) =>
    handleAuthErrorStatus(status),
}));

vi.mock("@/stores/auth", () => ({
  useAuthStore: {
    getState: () => getState(),
  },
}));

describe("fetchApiJson", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    handleAuthErrorStatus.mockReset();
    getState.mockReset();
    getState.mockReturnValue({ token: null, tenantId: null });
    vi.stubGlobal("fetch", fetchMock);
  });

  it("adds auth and tenant headers for browser-side requests", async () => {
    getState.mockReturnValue({
      token: "token-123",
      tenantId: "tenant-uuid-1",
    });
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const { fetchApiJson } = await import("@/lib/api/services/http");

    await fetchApiJson("projects");

    expect(fetchMock).toHaveBeenCalledWith("/api/v1/projects", {
      headers: {
        authorization: "Bearer token-123",
        "x-tenant-id": "tenant-uuid-1",
      },
      signal: expect.any(AbortSignal),
    });
  });

  it("routes browser-side auth failures through the canonical status handler", async () => {
    getState.mockReturnValue({
      token: "token-123",
      tenantId: "tenant-uuid-1",
    });
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: "Not authenticated",
          reason_code: "missing_or_invalid_token",
        }),
        {
          status: 401,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );

    const { fetchApiJson } = await import("@/lib/api/services/http");

    await expect(fetchApiJson("projects")).rejects.toThrow("Not authenticated");
    expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
  });

  it("does not inject browser auth headers during server-side loading", async () => {
    getState.mockReturnValue({
      token: "token-123",
      tenantId: "tenant-uuid-1",
    });
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const { fetchApiJson } = await import("@/lib/api/services/http");

    await fetchApiJson("projects", { server: true });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/projects",
      { signal: expect.any(AbortSignal) },
    );
  });

  it("forwards caller-provided authorization headers during server-side loading", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const { fetchApiJson } = await import("@/lib/api/services/http");

    await fetchApiJson("projects", {
      server: true,
      headers: { Authorization: "Bearer clerk-server-token" },
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/projects",
      {
        headers: { Authorization: "Bearer clerk-server-token" },
        signal: expect.any(AbortSignal),
      },
    );
  });

  describe("session refresh and timeout", () => {
    afterEach(() => {
      setAuthTokenRefresher(null);
      vi.useRealTimers();
    });

    it("refreshes the token and replays the request once on 401", async () => {
      getState.mockReturnValue({ token: "stale", tenantId: null });
      const refresher = vi.fn().mockImplementation(async () => {
        getState.mockReturnValue({ token: "fresh", tenantId: null });
        return "fresh";
      });
      setAuthTokenRefresher(refresher);
      fetchMock
        .mockResolvedValueOnce(new Response("{}", { status: 401 }))
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );

      const { fetchApiJson } = await import("@/lib/api/services/http");

      await expect(fetchApiJson("projects")).resolves.toEqual({ ok: true });
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(fetchMock.mock.calls[1][1].headers).toMatchObject({
        authorization: "Bearer fresh",
      });
      expect(handleAuthErrorStatus).not.toHaveBeenCalled();
    });

    it("routes to the auth-failure handler only when the retry is also 401", async () => {
      setAuthTokenRefresher(vi.fn().mockResolvedValue("fresh"));
      fetchMock
        .mockResolvedValueOnce(new Response("{}", { status: 401 }))
        .mockResolvedValueOnce(new Response("{}", { status: 401 }));

      const { fetchApiJson } = await import("@/lib/api/services/http");

      await expect(fetchApiJson("projects")).rejects.toThrow();
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });

    it("aborts a hung request after 30 s with the Spanish timeout message", async () => {
      vi.useFakeTimers();
      fetchMock.mockImplementation(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener("abort", () =>
              reject(new DOMException("aborted", "AbortError")),
            );
          }),
      );

      const { fetchApiJson } = await import("@/lib/api/services/http");

      const pending = fetchApiJson("projects");
      const assertion = expect(pending).rejects.toMatchObject({
        name: "RequestTimeoutError",
        message: "El servidor tarda en responder; inténtalo de nuevo.",
      });
      await vi.advanceTimersByTimeAsync(30_000);
      await assertion;
      expect(handleAuthErrorStatus).not.toHaveBeenCalled();
    });
  });
});
