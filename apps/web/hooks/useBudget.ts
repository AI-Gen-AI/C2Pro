/** Manual budget entries and document observations are separate contracts. */

import { useState, useCallback, useEffect } from "react";
import { useAuth } from "@clerk/nextjs";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api/client";

export type BudgetAmount = string | number;
export interface BudgetItem {
  id: string;
  project_id: string;
  name: string;
  code: string;
  amount: BudgetAmount;
}
export interface BudgetItemInput {
  name: string;
  code: string;
  amount: number;
}
export interface BudgetSourceLineItem {
  document_id: string;
  revision_id: string;
  source_locator: string;
  unit_sha256: string;
  name: string;
  amount: BudgetAmount | null;
  currency: string | null;
  status: "OBSERVED";
}
export interface BudgetDeclaredTotal {
  document_id: string;
  revision_id: string;
  source_locator: string;
  unit_sha256: string;
  amount: BudgetAmount | null;
  currency: string | null;
  status: "OBSERVED";
}
export interface BudgetSummary {
  project_id: string;
  items: BudgetItem[];
  source_line_items: BudgetSourceLineItem[];
  declared_totals: BudgetDeclaredTotal[];
  total_budget: BudgetAmount;
  spent_amount: BudgetAmount | null;
  remaining_budget: BudgetAmount | null;
  spent_amount_status: "UNKNOWN";
  spent_amount_cost_authority: false;
  currency: string;
}
interface UseBudgetOptions {
  projectId: string;
  enabled?: boolean;
}
interface UseBudgetReturn {
  budget: BudgetSummary | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  createItem: (item: BudgetItemInput) => Promise<BudgetItem | null>;
  updateItem: (
    itemId: string,
    item: Partial<BudgetItemInput>,
  ) => Promise<BudgetItem | null>;
  deleteItem: (itemId: string) => Promise<boolean>;
  selectedItem: BudgetItem | null;
  setSelectedItem: (item: BudgetItem | null) => void;
  refetch: () => void;
}

export function budgetQueryKey(
  orgId: string | null | undefined,
  userId: string | null | undefined,
  projectId: string,
) {
  return ["budget", orgId ?? null, userId ?? null, projectId] as const;
}

export function useBudget({
  projectId,
  enabled = true,
}: UseBudgetOptions): UseBudgetReturn {
  const { orgId, userId, isLoaded } = useAuth();
  const queryClient = useQueryClient();
  const [selectedItem, setSelectedItem] = useState<BudgetItem | null>(null);
  useEffect(() => {
    setSelectedItem(null);
  }, [orgId, userId, projectId]);
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: budgetQueryKey(orgId, userId, projectId),
    queryFn: async () =>
      (await apiClient.get<BudgetSummary>(`/projects/${projectId}/budget`))
        .data,
    enabled: Boolean(isLoaded && userId && projectId && enabled),
  });
  const createMutation = useMutation({
    mutationFn: async (item: BudgetItemInput) =>
      (
        await apiClient.post<BudgetItem>(
          `/projects/${projectId}/budget/items`,
          item,
        )
      ).data,
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: budgetQueryKey(orgId, userId, projectId),
      });
    },
  });
  const updateMutation = useMutation({
    mutationFn: async ({
      itemId,
      item,
    }: {
      itemId: string;
      item: Partial<BudgetItemInput>;
    }) =>
      (await apiClient.patch<BudgetItem>(`/budget/items/${itemId}`, item)).data,
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: budgetQueryKey(orgId, userId, projectId),
      });
    },
  });
  const deleteMutation = useMutation({
    mutationFn: async (itemId: string) => {
      await apiClient.delete(`/budget/items/${itemId}`);
      return true;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: budgetQueryKey(orgId, userId, projectId),
      });
    },
  });
  const createItem = useCallback(
    async (item: BudgetItemInput) => createMutation.mutateAsync(item),
    [createMutation],
  );
  const updateItem = useCallback(
    async (itemId: string, item: Partial<BudgetItemInput>) =>
      updateMutation.mutateAsync({ itemId, item }),
    [updateMutation],
  );
  const deleteItem = useCallback(
    async (itemId: string) => {
      await deleteMutation.mutateAsync(itemId);
      if (selectedItem?.id === itemId) setSelectedItem(null);
      return true;
    },
    [deleteMutation, selectedItem],
  );
  return {
    budget: data ?? null,
    isLoading,
    isError,
    error: error as Error | null,
    createItem,
    updateItem,
    deleteItem,
    selectedItem,
    setSelectedItem,
    refetch,
  };
}
