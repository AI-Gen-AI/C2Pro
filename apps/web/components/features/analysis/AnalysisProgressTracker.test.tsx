import { act } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@/src/tests/test-utils";
import { AnalysisProgressTracker } from "./AnalysisProgressTracker";

const authState = vi.hoisted(() => ({
  token: "test-token" as string | null,
}));

const handleAuthErrorStatus = vi.hoisted(() => vi.fn());

vi.mock("@/stores/auth", () => ({
  useAuthStore: {
    getState: () => authState,
  },
}));

vi.mock("@/lib/api/client", () => ({
  handleAuthErrorStatus,
}));

type Listener = (event: MessageEvent<string>) => void;

class MockEventSource {
  static instances: MockEventSource[] = [];
  onerror: (() => void) | null = null;
  readonly listeners = new Map<string, Listener[]>();
  readonly url: string;
  readonly withCredentials: boolean;

  constructor(url: string, init?: EventSourceInit) {
    this.url = url;
    this.withCredentials = init?.withCredentials ?? false;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: EventListenerOrEventListenerObject) {
    const callback =
      typeof listener === "function"
        ? (listener as Listener)
        : ((listener as EventListenerObject).handleEvent as Listener);
    const current = this.listeners.get(type) ?? [];
    this.listeners.set(type, [...current, callback]);
  }

  close() {}

  emit(type: string, data: unknown) {
    this.emitRaw(type, JSON.stringify(data));
  }

  emitRaw(type: string, data: string) {
    const event = new MessageEvent("message", { data });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }
}

describe("AnalysisProgressTracker", () => {
  beforeEach(() => {
    authState.token = "test-token";
    handleAuthErrorStatus.mockReset();
    MockEventSource.instances = [];
    vi.stubGlobal(
      "EventSource",
      MockEventSource as unknown as typeof EventSource,
    );
  });

  it("opens credentialed SSE without a bearer token in the URL", () => {
    render(<AnalysisProgressTracker projectId="proj-123" />);

    expect(MockEventSource.instances).toHaveLength(1);
    expect(MockEventSource.instances[0]?.url).toBe(
      "/api/v1/analysis/projects/proj-123/process/stream",
    );
    expect(MockEventSource.instances[0]?.url).not.toContain("access_token");
    expect(MockEventSource.instances[0]?.withCredentials).toBe(true);
  });

  it("turns stream auth loss into a session-expired state", () => {
    render(<AnalysisProgressTracker projectId="proj-123" />);

    authState.token = null;
    act(() => {
      MockEventSource.instances[0]?.onerror?.();
    });

    expect(handleAuthErrorStatus).toHaveBeenCalledWith(401);
    expect(screen.getByText(/la sesión ha caducado/i)).toBeInTheDocument();
  });

  it("maps technical stage events into four user-facing progress buckets", () => {
    render(<AnalysisProgressTracker projectId="proj-123" />);

    expect(screen.getByText("Lectura de documentos")).toBeInTheDocument();
    expect(screen.getByText("Extracción y contraste")).toBeInTheDocument();
    expect(screen.getByText("Revisión de calidad")).toBeInTheDocument();
    expect(screen.getByText("Finalización")).toBeInTheDocument();
    expect(screen.queryByText(/17-node LangGraph pipeline/i)).not.toBeInTheDocument();

    act(() => {
      MockEventSource.instances[0]?.emit("stage", {
        stage: 5,
        name: "WBS Extraction",
        progress: 35,
      });
    });

    expect(screen.getByText(/en curso: extracción y contraste/i)).toBeInTheDocument();
    expect(screen.getByText("35%")).toBeInTheDocument();
  });

  it("settles into a completed state and stops the finalizing spinner on the complete event", () => {
    const { container } = render(<AnalysisProgressTracker projectId="proj-123" />);
    const source = MockEventSource.instances[0]!;

    // Finalizing can legitimately be RUNNING while progress is already 100 (pre-complete).
    act(() => {
      source.emit("stage", { stage: 16, name: "Final Assembly", progress: 100 });
    });
    expect(screen.getByText(/en curso: finalización/i)).toBeInTheDocument();
    expect(screen.getByText("En curso")).toBeInTheDocument(); // progress=100 alone is NOT completion
    expect(container.querySelector(".animate-spin")).not.toBeNull(); // finalizing spinner is running

    // The complete event flips the whole tracker to COMPLETED.
    act(() => {
      source.emit("complete", { result: "ok" });
    });

    expect(screen.queryByText(/en curso: finalización/i)).not.toBeInTheDocument();
    expect(screen.getAllByText("Completado").length).toBeGreaterThan(0);
    expect(container.querySelector(".animate-spin")).toBeNull(); // spinner stopped
  });

  it("still reaches COMPLETED when the complete payload cannot be parsed", () => {
    // Residual to #556: `JSON.parse(event.data)` was the FIRST statement inside the complete
    // handler's try, so a malformed/empty payload threw before any setter ran. isComplete
    // stayed false and the tracker was left asserting "Currently: Finalizing" at 100% with a
    // live spinner even though the analysis had finished. The terminal state must not depend
    // on the payload parsing.
    const onComplete = vi.fn();
    const { container } = render(
      <AnalysisProgressTracker projectId="proj-123" onComplete={onComplete} />,
    );
    const source = MockEventSource.instances[0]!;

    act(() => {
      source.emit("stage", { stage: 17, name: "Persistence", progress: 100 });
      source.emitRaw("complete", "not-json{");
    });

    expect(screen.queryByText(/en curso: finalización/i)).not.toBeInTheDocument();
    expect(screen.getAllByText("Completado").length).toBeGreaterThan(0);
    expect(container.querySelector(".animate-spin")).toBeNull();
    expect(onComplete).toHaveBeenCalledWith(null);
  });
});
