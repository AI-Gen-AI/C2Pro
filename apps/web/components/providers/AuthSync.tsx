"use client";

import React from "react";
import { useAuth, useOrganization, useOrganizationList } from "@clerk/nextjs";
import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { handleAuthErrorStatus } from "@/lib/api/client";
import { setAuthContext, setAuthTokenRefresher } from "@/lib/api/auth-refresh";
import { useAuthStore } from "@/stores/auth";
import { getTenantIdFromOrganizationMetadata } from "@/lib/clerk-tenant";

type ClerkGetToken = ReturnType<typeof useAuth>["getToken"];

interface SignedInOrganizationEffectsProps {
  userId: string | null | undefined;
  sessionId: string | null | undefined;
  getToken: ClerkGetToken;
  isLoaded: boolean;
  organization: ReturnType<typeof useOrganization>["organization"];
  setAuth: (auth: { token: string | null; tenantId: string | null }) => void;
  onTokenSynchronized: () => void;
}

function SignedInOrganizationEffects({
  userId,
  sessionId,
  getToken,
  isLoaded,
  organization,
  setAuth,
  onTokenSynchronized,
}: SignedInOrganizationEffectsProps) {
  const { isLoaded: orgListLoaded, setActive, userMemberships } =
    useOrganizationList({
      userMemberships: {
        infinite: true,
      },
    });
  const organizationMemberships = userMemberships.data ?? [];
  const activationAttemptedFor = React.useRef<string | null>(null);

  useEffect(() => {
    if (!isLoaded || !orgListLoaded || organization) {
      return;
    }

    if (organizationMemberships.length !== 1) {
      return;
    }

    const [membership] = organizationMemberships;
    const organizationId = membership.organization.id;

    if (activationAttemptedFor.current === organizationId) {
      return;
    }
    activationAttemptedFor.current = organizationId;

    const activateOrganization = async () => {
      if (!setActive) {
        handleAuthErrorStatus(401);
        return;
      }

      try {
        // Do not synchronize auth from this effect. setActive changes Clerk's
        // active Organization and causes a rerender; the synchronization
        // effect below is the single writer to setAuth and always requests a
        // fresh token scoped to that active Organization.
        await setActive({ organization: organizationId });
      } catch (error) {
        console.error("AuthSync: Failed to activate organization", error);
        handleAuthErrorStatus(401);
      }
    };

    void activateOrganization();
  }, [
    getToken,
    isLoaded,
    orgListLoaded,
    organization,
    organizationMemberships,
    setActive,
  ]);

  useEffect(() => {
    if (!isLoaded) return;

    if (!organization && organizationMemberships.length === 1) {
      return;
    }

    // Any Organization change tears down this effect before the replacement
    // effect starts. Mark this instance cancelled so an older in-flight token
    // request can never commit after a newer Organization becomes active.
    let cancelled = false;

    // `background` syncs (interval / focus) must not sign the user out on a transient failure:
    // a real expiry is handled by the 401 refresh-and-retry in the HTTP layer.
    const sync = async (background = false, force = false): Promise<string | null> => {
      try {
        const token = organization
          ? await getToken({
              organizationId: organization.id,
              skipCache: true,
            })
          : force
            ? await getToken({ skipCache: true })
            : await getToken();

        if (cancelled) {
          return null;
        }

        if (!token) {
          if (!background) handleAuthErrorStatus(401);
          return null;
        }
        const tenantId = getTenantIdFromOrganizationMetadata(organization);

        if (cancelled) {
          return null;
        }

        // Commit the identity together with the token it belongs to: requests capture this key
        // when sent, and a 401 is only replayed/acted on while it is still the current one.
        setAuthContext({
          userId: userId ?? null,
          sessionId: sessionId ?? null,
          orgId: organization?.id ?? null,
          tenantId,
        });
        setAuth({ token, tenantId });
        onTokenSynchronized();
        return token;
      } catch (error) {
        if (cancelled) {
          return null;
        }
        console.error("AuthSync: Failed to get token", error);
        if (!background) handleAuthErrorStatus(401);
        return null;
      }
    };

    void sync();
    const interval = setInterval(() => void sync(true), 50_000);

    // Browsers throttle timers in background tabs, so the 50 s interval can lag far behind the
    // ~60 s Clerk token lifetime. Refresh as soon as the tab is visible/focused again.
    const refreshOnReturn = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      void sync(true, true);
    };
    window.addEventListener("focus", refreshOnReturn);
    document.addEventListener("visibilitychange", refreshOnReturn);

    // Lets the HTTP layer force a fresh token after a 401 and retry once.
    const refresher = () => sync(true, true);
    setAuthTokenRefresher(refresher);

    return () => {
      cancelled = true;
      clearInterval(interval);
      window.removeEventListener("focus", refreshOnReturn);
      document.removeEventListener("visibilitychange", refreshOnReturn);
      setAuthTokenRefresher(null);
    };
  }, [
    isLoaded,
    organization,
    organizationMemberships.length,
    userId,
    sessionId,
    getToken,
    onTokenSynchronized,
    setAuth,
  ]);

  return null;
}

interface SignedInAuthSyncProps {
  userId: string | null | undefined;
  sessionId: string | null | undefined;
  getToken: ClerkGetToken;
  isLoaded: boolean;
  queryClient: ReturnType<typeof useQueryClient>;
  setAuth: (auth: { token: string | null; tenantId: string | null }) => void;
  prevOrgId: string | null;
  onTokenSynchronized: () => void;
}

function SignedInAuthSync({
  userId,
  sessionId,
  getToken,
  isLoaded,
  queryClient,
  setAuth,
  prevOrgId,
  onTokenSynchronized,
}: SignedInAuthSyncProps) {
  const { organization } = useOrganization();

  useEffect(() => {
    const tenantId = getTenantIdFromOrganizationMetadata(organization);

    if (prevOrgId && tenantId && prevOrgId !== tenantId) {
      queryClient.clear();
    }
  }, [organization, prevOrgId, queryClient]);

  return (
    <SignedInOrganizationEffects
      userId={userId}
      sessionId={sessionId}
      getToken={getToken}
      isLoaded={isLoaded}
      organization={organization}
      setAuth={setAuth}
      onTokenSynchronized={onTokenSynchronized}
    />
  );
}
 
export function AuthSync({ children }: { children: React.ReactNode }) {
  const { getToken, isSignedIn, isLoaded, userId, sessionId } = useAuth();
  const queryClient = useQueryClient();
  const setAuth = useAuthStore((s) => s.setAuth);
  const clearAuth = useAuthStore((s) => s.clear);
  const prevOrgId = useAuthStore((s) => s.tenantId);
  const [isTokenSynchronized, setIsTokenSynchronized] = React.useState(false);
  const markTokenSynchronized = React.useCallback(
    () => setIsTokenSynchronized(true),
    [],
  );

  useEffect(() => {
    // Wait for Clerk to load before doing anything
    if (!isLoaded) {
      setIsTokenSynchronized(false);
      return;
    }

    if (!isSignedIn) {
      setAuthContext(null);
      clearAuth();
      setIsTokenSynchronized(true);
      return;
    }

    setIsTokenSynchronized(false);
  }, [isLoaded, isSignedIn, clearAuth]);

  return (
    <>
      {isSignedIn ? (
        <SignedInAuthSync
          userId={userId}
          sessionId={sessionId}
          getToken={getToken}
          isLoaded={isLoaded}
          queryClient={queryClient}
          setAuth={setAuth}
          prevOrgId={prevOrgId}
          onTokenSynchronized={markTokenSynchronized}
        />
      ) : null}
      {isLoaded && (!isSignedIn || isTokenSynchronized) ? children : null}
    </>
  );
}
