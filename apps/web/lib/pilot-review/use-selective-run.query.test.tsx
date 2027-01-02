import { act, renderHook, waitFor } from "@testing-library/react";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSelectiveRun } from "./use-selective-run";

/** React Query real; solo se simula el transporte. */
const transport = vi.hoisted(() => ({ fail: false, calls: 0 }));

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  orvalApiClient: async () => {
    transport.calls += 1;
    await Promise.resolve();
    if (transport.fail) throw new Error("500");
    return { items: [], selective_reviews: [] };
  },
}));

function setup(projectId: string | null = "p1") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(() => useSelectiveRun(projectId as string), { wrapper });
  const state = () => ({ isLoading: result.current.isLoading, isError: result.current.isError });
  const refetch = () =>
    act(async () => {
      await client.refetchQueries();
    });
  return { client, state, refetch };
}

const READ = { isLoading: false, isError: false };
const WAITING = { isLoading: true, isError: false };
const FAILED = { isLoading: false, isError: true };

describe("useSelectiveRun con React Query real", () => {
  beforeEach(() => {
    transport.fail = false;
    transport.calls = 0;
  });
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  it("espera mientras carga y da la lectura por hecha al llegar los datos", async () => {
    const { state } = setup();
    expect(state()).toEqual(WAITING);
    await waitFor(() => expect(state()).toEqual(READ));
  });

  it("un error inicial es error, no lectura pendiente, y se recupera", async () => {
    transport.fail = true;
    const { state, refetch } = setup();
    await waitFor(() => expect(state()).toEqual(FAILED));
    transport.fail = false;
    await refetch();
    await waitFor(() => expect(state()).toEqual(READ));
  });

  it("sin red no pide nada y sigue pendiente hasta que vuelve la conexión", async () => {
    onlineManager.setOnline(false);
    const { client, state } = setup();
    await waitFor(() =>
      expect(client.getQueryCache().getAll()[0]?.state.fetchStatus).toBe("paused"),
    );
    expect(transport.calls).toBe(0);
    expect(state()).toEqual(WAITING);
    act(() => onlineManager.setOnline(true));
    await waitFor(() => expect(state()).toEqual(READ));
  });

  it("con datos previos, un refresco fallido es error y quedarse sin red conserva la lectura", async () => {
    const { client, state, refetch } = setup();
    await waitFor(() => expect(state()).toEqual(READ));
    transport.fail = true;
    await refetch();
    await waitFor(() => expect(state()).toEqual(FAILED));
    transport.fail = false;
    await refetch();
    await waitFor(() => expect(state()).toEqual(READ));
    onlineManager.setOnline(false);
    act(() => {
      void client.invalidateQueries();
    });
    expect(state()).toEqual(READ);
  });

  it("una consulta deshabilitada no cuenta como leída", () => {
    const { state } = setup(null);
    expect(transport.calls).toBe(0);
    expect(state()).toEqual(WAITING);
  });
});
