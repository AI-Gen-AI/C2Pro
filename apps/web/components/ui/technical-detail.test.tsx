import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TechnicalDetail } from "./technical-detail";

const { role } = vi.hoisted(() => ({ role: { current: "org:member" as string | null } }));
const membership = vi.hoisted(() => ({ value: null as { role: string } | null }));
vi.mock("@clerk/nextjs", () => ({
  useOrganization: () => ({ isLoaded: true, membership: role.current ? membership.value : null }),
}));

afterEach(cleanup);

describe("TechnicalDetail", () => {
  it("shows the raw error, collapsed, to organisation administrators only", () => {
    membership.value = { role: "org:admin" };
    render(<TechnicalDetail error={new Error("Connection refused")} />);
    const detail = screen.getByTestId("technical-detail");
    expect(detail.tagName).toBe("DETAILS");
    expect(detail).not.toHaveAttribute("open");
    expect(detail).toHaveTextContent("Connection refused");
  });
  it("shows nothing to other members or when there is no error", () => {
    membership.value = { role: "org:member" };
    const { container } = render(<TechnicalDetail error={new Error("Connection refused")} />);
    expect(container).toBeEmptyDOMElement();
    cleanup();
    membership.value = { role: "org:admin" };
    const none = render(<TechnicalDetail error={null} />);
    expect(none.container).toBeEmptyDOMElement();
  });
});
