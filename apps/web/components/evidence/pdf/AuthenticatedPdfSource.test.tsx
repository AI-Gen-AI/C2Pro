import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthenticatedPdfSource } from "./AuthenticatedPdfSource";
import { useAuthStore } from "@/stores/auth";

const auth = vi.hoisted(() => ({
  isLoaded: true, isSignedIn: true, userId: "user-a", sessionId: "session-a",
  orgId: "org-a", orgRole: "org:member", getToken: vi.fn(),
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));
vi.mock("@/config/env", () => ({ env: { API_BASE_URL: "/api" } }));

const fetchPdf = vi.fn();
const createUrl = vi.fn();
const revokeUrl = vi.fn();
const url = "/api/documents/synthetic/download?revision_id=r1";
function viewer(sourceUrl = url) {
  return <AuthenticatedPdfSource url={sourceUrl}>{(source) => <div data-testid="source">{source}</div>}</AuthenticatedPdfSource>;
}
beforeEach(() => {
  Object.assign(auth, {isLoaded:true, isSignedIn:true, userId:"user-a", sessionId:"session-a", orgId:"org-a", orgRole:"org:member"});
  auth.getToken.mockReset().mockResolvedValue("fresh-synthetic-token");
  fetchPdf.mockReset().mockImplementation(async () => ({status:200, blob:async()=>new Blob(["%PDF-1.7 synthetic"],{type:"application/pdf"})}));
  createUrl.mockReset().mockImplementation(() => "blob:local-" + createUrl.mock.calls.length);
  revokeUrl.mockReset();
  vi.stubGlobal("fetch", fetchPdf);
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {createObjectURL:createUrl, revokeObjectURL:revokeUrl}));
  useAuthStore.getState().setAuth({token:"initial",tenantId:"tenant-a"});
});
afterEach(() => {cleanup();useAuthStore.getState().clear();vi.unstubAllGlobals();});
describe("viewer-scoped authenticated PDF", () => {
  it("downloads once for three token rotations, using a fresh credential", async () => {
    render(viewer());
    await screen.findByTestId("source");
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(auth.getToken).toHaveBeenCalledWith({organizationId:"org-a",skipCache:true});
    expect(fetchPdf.mock.calls[0][1].headers.Authorization).toBe("Bearer fresh-synthetic-token");
    for (const token of ["rotated1","rotated2","rotated3"]) {
      act(()=>useAuthStore.getState().setAuth({token,tenantId:"tenant-a"}));
    }
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(createUrl).toHaveBeenCalledTimes(1);
  });
  it("revokes the old source on revision, identity, tenant and logout", async () => {
    const view=render(viewer());
    await screen.findByTestId("source");
    view.rerender(viewer(url.replace("r1","r2")));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(2));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-1");
    auth.sessionId="session-b";
    auth.userId="user-b";
    view.rerender(viewer(url.replace("r1","r2")));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(3));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-2");
    act(()=>useAuthStore.getState().setAuth({token:"new",tenantId:"tenant-b"}));
    await waitFor(()=>expect(createUrl).toHaveBeenCalledTimes(4));
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-3");
    act(()=>useAuthStore.getState().clear());
    expect(screen.queryByTestId("source")).toBeNull();
    expect(revokeUrl).toHaveBeenCalledWith("blob:local-4");
    expect(fetchPdf).toHaveBeenCalledTimes(4);
  });
  it.each([401,403])("fails closed on HTTP %s, no PDF source", async (status) => {
    fetchPdf.mockResolvedValueOnce({status});
    render(viewer());
    await screen.findByRole("alert");
    expect(createUrl).not.toHaveBeenCalled();
    expect(screen.queryByTestId("source")).toBeNull();
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("Reintentar"));
    await screen.findByTestId("source");
    expect(auth.getToken).toHaveBeenCalledTimes(2);
  });
  it("refuses to forward credentials to an external URL", async () => {
    render(viewer("https://example.invalid/api/documents/synthetic/download"));
    await screen.findByRole("alert");
    expect(fetchPdf).not.toHaveBeenCalled();
    expect(auth.getToken).not.toHaveBeenCalled();
  });
  it("does not expose late bytes after logout", async () => {
    let finish!: (value:unknown)=>void;
    fetchPdf.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
    render(viewer());
    await waitFor(()=>expect(fetchPdf).toHaveBeenCalledTimes(1));
    act(()=>useAuthStore.getState().clear());
    await act(async()=>finish({status:200,blob:async()=>new Blob(["synthetic"],{type:"application/pdf"})}));
    expect(screen.queryByTestId("source")).toBeNull();
    expect(createUrl).not.toHaveBeenCalled();
    expect(fetchPdf.mock.calls[0][1].signal.aborted).toBe(true);
  });
});
