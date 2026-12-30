import { renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { PilotFinding } from "./findings";

const review = vi.hoisted(() => vi.fn().mockResolvedValue({}));
vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  reviewAlertApiV1AlertsAlertIdReviewPost: review,
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey: (id: string) => ["alerts", id],
}));
vi.mock("@/lib/api/generated/coherence-dashboard/coherence-dashboard", () => ({
  getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey: (id: string) => ["dash", id],
}));

import { useFindingDecision } from "./use-finding-decision";

const finding = { id: "alert-7" } as PilotFinding;

function setup() {
  const client = new QueryClient();
  const spy = vi.spyOn(client, "invalidateQueries");
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { spy, ...renderHook(() => useFindingDecision("p1"), { wrapper }) };
}

describe("useFindingDecision", () => {
  it("confirms through the alert review endpoint and refreshes alerts and the dashboard", async () => {
    const { result, spy } = setup();
    await result.current(finding, "CONFIRMED", "ignored");
    expect(review).toHaveBeenCalledWith("alert-7", { decision: "approve", comment: "" });
    expect(spy).toHaveBeenCalledWith({ queryKey: ["alerts", "p1"] });
    expect(spy).toHaveBeenCalledWith({ queryKey: ["dash", "p1"] });
  });

  it("rejects with the trimmed reason and refuses an empty one without calling the API", async () => {
    review.mockClear();
    const { result } = setup();
    await expect(result.current(finding, "DISMISSED", "   ")).rejects.toThrow("Escribe el motivo");
    expect(review).not.toHaveBeenCalled();
    await result.current(finding, "DISMISSED", "  ya cubierto ");
    expect(review).toHaveBeenCalledWith("alert-7", { decision: "reject", comment: "ya cubierto" });
  });
});
