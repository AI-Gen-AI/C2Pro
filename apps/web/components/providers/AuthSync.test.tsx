import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import { AuthSync } from "./AuthSync";
import {
  authContextKey,
  getAuthContextKey,
  refreshAuthToken,
  setAuthTokenRefresher,
} from "@/lib/api/auth-refresh";
import { act } from "@testing-library/react";

const setAuth = vi.fn();
const clearAuth = vi.fn();
const handleAuthErrorStatus = vi.fn();
const clearCache = vi.fn();
let tenantIdInStore = "tenant-uuid-1";
let organizationId: string | null = "org-1";
let organizationTenantId: string | null = "tenant-uuid-1";
let organizationMemberships: Array<{ organization: { id: string } }> = [];
let isSignedIn = true;
let isLoaded = true;
let getTokenMock = vi.fn().mockResolvedValue("token-123");
const setActiveMock = vi.fn();
const useOrganizationListMock = vi.fn();
const useOrganizationMock = vi.fn();

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    isSignedIn,
    isLoaded,
    userId: "user-1",
    sessionId: "sess-1",
    getToken: getTokenMock,
  }),
  useOrganization: () =>
    useOrganizationMock() ?? {
      organization: organizationId
        ? {
            id: organizationId,
            publicMetadata: organizationTenantId ? { tenant_id: organizationTenantId } : {},
          }
        : null,
    },
  useOrganizationList: (...args: unknown[]) =>
    useOrganizationListMock(...args) ?? {
      isLoaded,
      setActive: setActiveMock,
      userMemberships: {
        data: organizationMemberships,
      },
    },
  ClerkProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("@tanstack/react-query", async () => {
  const actual = await vi.importActual<typeof import("@tanstack/react-query")>(
    "@tanstack/react-query",
  );
  return {
    ...actual,
    useQueryClient: () => ({
      clear: clearCache,
    }),
  };
});

vi.mock("@/stores/auth", () => ({
  useAuthStore: (
    selector: (state: {
      setAuth: typeof setAuth;
      clear: typeof clearAuth;
      tenantId: string | null;
    }) => unknown,
  ) => selector({ setAuth, clear: clearAuth, tenantId: tenantIdInStore }),
}));

vi.mock("@/lib/api/client", () => ({
  handleAuthErrorStatus: (...args: unknown[]) => handleAuthErrorStatus(...args),
}));

vi.mock("@/lib/api/generated", () => ({}));

describe("AuthSync", () => {
  beforeEach(() => {
    getTokenMock = vi.fn().mockResolvedValue("token-123");
    setAuth.mockReset();
    clearAuth.mockReset();
    clearCache.mockReset();
    handleAuthErrorStatus.mockReset();
    setActiveMock.mockReset();
    useOrganizationListMock.mockReset();
    useOrganizationMock.mockReset();
    // Keep the same Clerk organization across renders until its identity or metadata changes.
    let organization: { id: string; publicMetadata: { tenant_id?: string } } | null = null;
    useOrganizationMock.mockImplementation(() => {
      if (organizationId === null) {
        organization = null;
      } else if (
        organization?.id !== organizationId ||
        organization.publicMetadata.tenant_id !== (organizationTenantId ?? undefined)
      ) {
        organization = {
          id: organizationId,
          publicMetadata: organizationTenantId ? { tenant_id: organizationTenantId } : {},
        };
      }
      return { organization };
    });
    useOrganizationListMock.mockImplementation(() => ({
      isLoaded,
      setActive: setActiveMock,
      userMemberships: {
        data: organizationMemberships,
      },
    }));
    tenantIdInStore = "tenant-uuid-1";
    organizationId = "org-1";
    organizationTenantId = "tenant-uuid-1";
    organizationMemberships = [{ organization: { id: "org-1" } }];
    isSignedIn = true;
    isLoaded = true;
  });

  it("syncs Clerk token and internal tenant UUID into Zustand", async () => {
    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => expect(screen.getByText("Child")).toBeInTheDocument());
    await waitFor(() =>
      expect(getTokenMock).toHaveBeenCalledWith({
        organizationId: "org-1",
        skipCache: true,
      }),
    );
    await waitFor(() =>
      expect(setAuth).toHaveBeenCalledWith({
        token: "token-123",
        tenantId: "tenant-uuid-1",
      }),
    );
  });

  it("TS-FRT-192-AUTH-001 waits for Clerk token synchronization before rendering protected children", async () => {
    let resolveToken: (token: string) => void;
    getTokenMock = vi.fn(
      () =>
        new Promise<string>((resolve) => {
          resolveToken = resolve;
        }),
    );

    renderWithProviders(
      <AuthSync>
        <div>Token dependent child</div>
      </AuthSync>,
    );

    expect(screen.queryByText("Token dependent child")).not.toBeInTheDocument();

    resolveToken!("token-123");

    await waitFor(() =>
      expect(screen.getByText("Token dependent child")).toBeInTheDocument(),
    );
  });

  it("clears the query cache on org switch and discards a late token from the previous org", async () => {
    let resolveOldToken: (token: string) => void;
    const oldToken = new Promise<string>((resolve) => {
      resolveOldToken = resolve;
    });
    getTokenMock.mockReturnValueOnce(oldToken).mockResolvedValue("new-org-token");

    const view = renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );
    expect(getTokenMock).toHaveBeenCalledWith({
      organizationId: "org-1",
      skipCache: true,
    });
    expect(setAuth).not.toHaveBeenCalled();

    organizationId = "org-2";
    organizationTenantId = "tenant-uuid-2";
    view.rerender(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => expect(clearCache).toHaveBeenCalled());
    await waitFor(() =>
      expect(setAuth).toHaveBeenCalledWith({
        token: "new-org-token",
        tenantId: "tenant-uuid-2",
      }),
    );

    await act(async () => {
      resolveOldToken!("old-org-token");
    });
    expect(setAuth).toHaveBeenCalledTimes(1);
    expect(handleAuthErrorStatus).not.toHaveBeenCalled();
  });

  it("treats missing Clerk tokens as auth failures instead of leaving protected views ambiguous", async () => {
    getTokenMock = vi.fn().mockResolvedValue(null);

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("clears local auth state immediately when Clerk reports the user is signed out", async () => {
    isSignedIn = false;

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(clearAuth).toHaveBeenCalled();
    });
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("does not clear the query cache when the tenant remains unchanged", async () => {
    tenantIdInStore = "tenant-uuid-1";
    organizationId = "org-1";
    organizationTenantId = "tenant-uuid-1";

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(setAuth).toHaveBeenCalledWith({
        token: "token-123",
        tenantId: "tenant-uuid-1",
      });
    });
    expect(clearCache).not.toHaveBeenCalled();
  });

  it("treats token retrieval exceptions as auth failures", async () => {
    getTokenMock = vi.fn().mockRejectedValue(new Error("clerk unavailable"));

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("auto-activates the only organization membership but does not synchronize before it is active", async () => {
    organizationId = null;
    organizationTenantId = null;
    organizationMemberships = [{ organization: { id: "org-solo" } }];

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(setActiveMock).toHaveBeenCalledWith({ organization: "org-solo" });
    });
    expect(getTokenMock).not.toHaveBeenCalled();
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("fails closed when the only organization cannot be activated", async () => {
    organizationId = null;
    organizationTenantId = null;
    organizationMemberships = [{ organization: { id: "org-solo" } }];
    setActiveMock.mockRejectedValueOnce(new Error("activation failed"));

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });
    expect(getTokenMock).not.toHaveBeenCalled();
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("fails closed when Clerk does not expose setActive for the sole organization", async () => {
    organizationId = null;
    organizationTenantId = null;
    organizationMemberships = [{ organization: { id: "org-solo" } }];
    useOrganizationListMock.mockImplementation(() => ({
      isLoaded: true,
      setActive: undefined,
      userMemberships: {
        data: organizationMemberships,
      },
    }));

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });
    expect(getTokenMock).not.toHaveBeenCalled();
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("fails closed when the active Organization token refresh returns null", async () => {
    organizationId = "org-solo";
    organizationTenantId = "tenant-solo";
    organizationMemberships = [{ organization: { id: "org-solo" } }];
    getTokenMock.mockResolvedValueOnce(null);

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    });
    expect(getTokenMock).toHaveBeenCalledWith({
      organizationId: "org-solo",
      skipCache: true,
    });
    expect(setActiveMock).not.toHaveBeenCalled();
    expect(setAuth).not.toHaveBeenCalled();
  });

  it("does not auto-activate when multiple organization memberships are available", async () => {
    organizationId = null;
    organizationTenantId = null;
    organizationMemberships = [
      { organization: { id: "org-1" } },
      { organization: { id: "org-2" } },
    ];

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(setAuth).toHaveBeenCalledWith({
        token: "token-123",
        tenantId: null,
      });
    });
    expect(setActiveMock).not.toHaveBeenCalled();
  });

  it("does not subscribe to organization memberships when the user is signed out", async () => {
    isSignedIn = false;

    renderWithProviders(
      <AuthSync>
        <div>Child</div>
      </AuthSync>,
    );

    await waitFor(() => {
      expect(clearAuth).toHaveBeenCalled();
    });
    expect(useOrganizationMock).not.toHaveBeenCalled();
    expect(useOrganizationListMock).not.toHaveBeenCalled();
  });

  describe("token freshness", () => {
    it("commits the user/session/org/tenant context together with the token", async () => {
      renderWithProviders(
        <AuthSync>
          <div>Child</div>
        </AuthSync>,
      );
      await waitFor(() => expect(setAuth).toHaveBeenCalled());
      expect(getAuthContextKey()).toBe(
        authContextKey({
          userId: "user-1",
          sessionId: "sess-1",
          orgId: "org-1",
          tenantId: "tenant-uuid-1",
        }),
      );
    });

    it("refreshes with skipCache when the window regains focus", async () => {
      renderWithProviders(
        <AuthSync>
          <div>Child</div>
        </AuthSync>,
      );
      await waitFor(() => expect(setAuth).toHaveBeenCalled());
      const setAuthCallsBefore = setAuth.mock.calls.length;
      getTokenMock.mockClear();

      await act(async () => {
        window.dispatchEvent(new Event("focus"));
      });

      await waitFor(() =>
        expect(getTokenMock).toHaveBeenCalledWith({
          organizationId: "org-1",
          skipCache: true,
        }),
      );
      await waitFor(() =>
        expect(setAuth.mock.calls.length).toBeGreaterThan(setAuthCallsBefore),
      );
    });

    it("refreshes when the tab becomes visible again, and not while it is hidden", async () => {
      renderWithProviders(
        <AuthSync>
          <div>Child</div>
        </AuthSync>,
      );
      await waitFor(() => expect(setAuth).toHaveBeenCalledTimes(1));
      getTokenMock.mockClear();

      const visibility = vi.spyOn(document, "visibilityState", "get");
      visibility.mockReturnValue("hidden");
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      expect(getTokenMock).not.toHaveBeenCalled();

      visibility.mockReturnValue("visible");
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await waitFor(() => expect(getTokenMock).toHaveBeenCalledTimes(1));
      visibility.mockRestore();
    });

    it("does not sign the user out when a background refresh fails", async () => {
      const offline = new Error("offline");
      const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
      // Go offline as soon as the initial token is committed, before the protected UI renders.
      setAuth.mockImplementationOnce(() => {
        getTokenMock.mockRejectedValue(offline);
      });

      try {
        renderWithProviders(
          <AuthSync>
            <div>Child</div>
          </AuthSync>,
        );
        expect(await screen.findByText("Child")).toBeInTheDocument();
        expect(handleAuthErrorStatus).not.toHaveBeenCalled();
        expect(getTokenMock).toHaveBeenCalledTimes(1);

        await act(async () => {
          window.dispatchEvent(new Event("focus"));
        });

        expect(getTokenMock).toHaveBeenCalledTimes(2);
        expect(consoleError).toHaveBeenCalledWith("AuthSync: Failed to get token", offline);
        expect(handleAuthErrorStatus).not.toHaveBeenCalled();
      } finally {
        consoleError.mockRestore();
      }
    });

    it("registers a refresher the HTTP layer can use after a 401, and unregisters on unmount", async () => {
      const view = renderWithProviders(
        <AuthSync>
          <div>Child</div>
        </AuthSync>,
      );
      await waitFor(() => expect(setAuth).toHaveBeenCalledTimes(1));
      getTokenMock.mockResolvedValue("rotated-token");

      await expect(refreshAuthToken()).resolves.toEqual({
        kind: "ok",
        token: "rotated-token",
      });
      expect(getTokenMock).toHaveBeenLastCalledWith({
        organizationId: "org-1",
        skipCache: true,
      });
      expect(setAuth).toHaveBeenLastCalledWith({
        token: "rotated-token",
        tenantId: "tenant-uuid-1",
      });

      view.unmount();
      await expect(refreshAuthToken()).resolves.toEqual({ kind: "failed" });
      setAuthTokenRefresher(null);
    });
  });
});
