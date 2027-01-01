import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  createTestQueryClient,
  createTestWrapper,
} from "@/src/tests/test-utils";
import { budgetQueryKey, useBudget } from "./useBudget";

const { apiClientMock, auth } = vi.hoisted(() => ({
  apiClientMock: {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
  auth: {
    orgId: "org-1" as string | null,
    userId: "user-1" as string | null,
    isLoaded: true,
  },
}));

vi.mock("@/lib/api/client", () => ({ apiClient: apiClientMock }));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));

describe("useBudget canonical contract", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.orgId = "org-1";
    auth.userId = "user-1";
    auth.isLoaded = true;
    apiClientMock.get.mockResolvedValue({ data: null });
  });

  it("keys the request by organization, user, and project", () => {
    expect(budgetQueryKey("org-1", "user-1", "project-1")).toEqual([
      "budget",
      "org-1",
      "user-1",
      "project-1",
    ]);
    expect(budgetQueryKey(null, "user-1", "project-1")).toEqual([
      "budget",
      null,
      "user-1",
      "project-1",
    ]);
  });

  it("does not fetch before a signed-in session is loaded", () => {
    auth.isLoaded = false;
    renderHook(() => useBudget({ projectId: "project-1" }), {
      wrapper: createTestWrapper(),
    });
    expect(apiClientMock.get).not.toHaveBeenCalled();
  });

  it("returns the canonical response without fabricating actual spend fields", async () => {
    apiClientMock.get.mockResolvedValue({
      data: {
        project_id: "project-1",
        items: [],
        source_line_items: [],
        declared_totals: [],
        total_budget: "100000.00",
        spent_amount: null,
        remaining_budget: null,
        spent_amount_status: "UNKNOWN",
        spent_amount_cost_authority: false,
        currency: "EUR",
      },
    });

    const { result } = renderHook(() => useBudget({ projectId: "project-1" }), {
      wrapper: createTestWrapper(),
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.budget).toMatchObject({
      total_budget: "100000.00",
      spent_amount: null,
      remaining_budget: null,
    });
  });

  it("keeps a different selected item after deleting another item", async () => {
    apiClientMock.delete.mockResolvedValue({});
    const { result } = renderHook(
      () => useBudget({ projectId: "project-1", enabled: false }),
      {
        wrapper: createTestWrapper(),
      },
    );

    act(() => {
      result.current.setSelectedItem({
        id: "item-other",
        project_id: "project-1",
        name: "Other",
        code: "MAN-OTHER",
        amount: "100.00",
      });
    });
    await act(async () => {
      await result.current.deleteItem("item-deleted");
    });

    expect(result.current.selectedItem?.id).toBe("item-other");
  });

  it("surfaces fetch failures", async () => {
    apiClientMock.get.mockRejectedValueOnce(new Error("Network error"));
    const { result } = renderHook(() => useBudget({ projectId: "project-1" }), {
      wrapper: createTestWrapper(),
    });

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error).toBeInstanceOf(Error);
  });

  it("PATCHes a canonical item and invalidates the active actor cache key", async () => {
    apiClientMock.patch.mockResolvedValue({
      data: {
        id: "item-1",
        project_id: "project-1",
        name: "Reserva",
        code: "MAN-002",
        amount: "275.50",
      },
    });
    const queryClient = createTestQueryClient();
    const invalidateQueries = vi.spyOn(queryClient, "invalidateQueries");
    const { result } = renderHook(
      () => useBudget({ projectId: "project-1", enabled: false }),
      { wrapper: createTestWrapper({ queryClient }) },
    );

    await act(async () => {
      await result.current.updateItem("item-1", {
        code: "MAN-002",
        amount: 275.5,
      });
    });

    expect(apiClientMock.patch).toHaveBeenCalledWith("/budget/items/item-1", {
      code: "MAN-002",
      amount: 275.5,
    });
    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: budgetQueryKey("org-1", "user-1", "project-1"),
    });
  });

  it("sends the canonical manual item payload and clears selection after deletion", async () => {
    apiClientMock.post.mockResolvedValue({
      data: {
        id: "item-1",
        project_id: "project-1",
        name: "Reserva",
        code: "MAN-001",
        amount: "250.00",
      },
    });
    apiClientMock.delete.mockResolvedValue({});
    const { result } = renderHook(() => useBudget({ projectId: "project-1" }), {
      wrapper: createTestWrapper(),
    });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    await act(async () => {
      await result.current.createItem({
        name: "Reserva",
        code: "MAN-001",
        amount: 250,
      });
    });
    expect(apiClientMock.post).toHaveBeenCalledWith(
      "/projects/project-1/budget/items",
      { name: "Reserva", code: "MAN-001", amount: 250 },
    );
    act(() =>
      result.current.setSelectedItem({
        id: "item-1",
        project_id: "project-1",
        name: "Reserva",
        code: "MAN-001",
        amount: "250.00",
      }),
    );
    await act(async () => {
      await result.current.deleteItem("item-1");
    });
    expect(result.current.selectedItem).toBeNull();
  });
});
