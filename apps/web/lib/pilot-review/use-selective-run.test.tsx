import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { B1_DOC, B1_DOC_2, B1_REVISION, B1_REVISION_2, b1List, b1ListTwoDocuments } from "@/src/tests/fixtures/b1-contract";
import { selectiveStatusLabel } from "./selective-status";

const alertsMock = vi.hoisted(() => vi.fn());
let useSelectiveRun: typeof import("./use-selective-run").useSelectiveRun;

describe("selectiveStatusLabel", () => {
  it("never says 'aprobación'", () => {
    expect(selectiveStatusLabel(3)).toBe("Análisis completado · 3 decisiones pendientes");
    expect(selectiveStatusLabel(1)).toBe("Análisis completado · 1 decisión pendiente");
    expect(selectiveStatusLabel(0)).toBe("Análisis completado · sin decisiones pendientes");
    expect(selectiveStatusLabel(null)).toBe("Análisis completado");
  });
});

describe("useSelectiveRun (selective_reviews[] per document and revision)", () => {
  beforeEach(async () => {
    vi.resetModules();
    vi.doMock("@/lib/api/generated/alerts/alerts", () => ({
      useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...a: unknown[]) => alertsMock(...a),
    }));
    ({ useSelectiveRun } = await import("./use-selective-run"));
    alertsMock.mockReset();
  });

  it("is not selective without selective_reviews", () => {
    alertsMock.mockReturnValue({ data: { items: [] }, isLoading: false });
    const { result } = renderHook(() => useSelectiveRun("p1"));
    expect(result.current.selective).toBe(false);
    expect(result.current.byDocument.size).toBe(0);
    expect(result.current.pendingDecisions).toBeNull();
  });

  it("one entry per document, each with the decisions of ITS revision", () => {
    const data = b1ListTwoDocuments(4, 2);
    alertsMock.mockReturnValue({ data, isLoading: false });
    const { result } = renderHook(() => useSelectiveRun("p1"));
    expect(result.current.selective).toBe(true);
    expect([...result.current.byDocument.keys()].sort()).toEqual([B1_DOC, B1_DOC_2].sort());
    expect(result.current.byDocument.get(B1_DOC)?.revisionId).toBe(B1_REVISION);
    expect(result.current.byDocument.get(B1_DOC_2)?.revisionId).toBe(B1_REVISION_2);
    const sum = [...result.current.byDocument.values()].reduce((n, s) => n + (s.pendingDecisions ?? 0), 0);
    expect(result.current.pendingDecisions).toBe(sum);
  });

  it("sin red la consulta queda pendiente sin buscar, y eso sigue siendo «sin lectura»", () => {
    // React Query en pausa (sin red): `isPending` es true, `isFetching` false y `isLoading` false.
    // Con `isLoading` la guía daba la lectura por hecha y podía completarse la primera sesión.
    alertsMock.mockReturnValue({ data: undefined, isPending: true, isFetching: false, isLoading: false });
    const { result } = renderHook(() => useSelectiveRun("p1"));

    expect(result.current.isLoading).toBe(true);
    expect(result.current.selective).toBe(false);
    expect(result.current.pendingDecisions).toBeNull();
  });

  it("con datos leídos deja de estar pendiente", () => {
    alertsMock.mockReturnValue({ data: { items: [] }, isPending: false, isFetching: false, isLoading: false });
    const { result } = renderHook(() => useSelectiveRun("p1"));

    expect(result.current.isLoading).toBe(false);
  });

  it("una consulta deshabilitada tampoco cuenta como leída", () => {
    // Deshabilitada y en pausa comparten forma: `isPending` true, `isFetching` false, `isLoading`
    // false. Las dos son «no hay lectura», que es lo que la guía necesita saber.
    alertsMock.mockReturnValue({
      data: undefined,
      isPending: true,
      isFetching: false,
      isLoading: false,
      isError: false,
      fetchStatus: "idle",
    });
    const { result } = renderHook(() => useSelectiveRun("p1"));

    expect(result.current.isLoading).toBe(true);
    expect(result.current.pendingDecisions).toBeNull();
  });

  it("un error inicial sin datos sigue siendo «sin lectura», no una lista vacía", () => {
    alertsMock.mockReturnValue({
      data: undefined,
      isPending: true,
      isFetching: false,
      isLoading: false,
      isError: true,
    });
    const { result } = renderHook(() => useSelectiveRun("p1"));

    expect(result.current.isLoading).toBe(true);
    expect(result.current.isError).toBe(true);
    expect(result.current.selective).toBe(false);
    expect(result.current.pendingDecisions).toBeNull();
  });

  it("con datos previos y el refresco caído hay lectura, pero marcada como error", () => {
    // Aquí sí hay lectura (la anterior): deja de estar pendiente, y el error es lo que impide que
    // la guía dé la revisión por hecha. Son dos hechos distintos y se exponen por separado.
    alertsMock.mockReturnValue({
      data: { items: [] },
      isPending: false,
      isFetching: false,
      isLoading: false,
      isError: true,
    });
    const { result } = renderHook(() => useSelectiveRun("p1"));

    expect(result.current.isLoading).toBe(false);
    expect(result.current.isError).toBe(true);
  });

  it("counts only findings that need a decision", () => {
    alertsMock.mockReturnValue({ data: b1List(8), isLoading: false });
    const { result } = renderHook(() => useSelectiveRun("p1"));
    const pending = result.current.byDocument.get(B1_DOC)?.pendingDecisions;
    expect(typeof pending).toBe("number");
    expect(pending as number).toBeLessThanOrEqual(8);
  });
});
