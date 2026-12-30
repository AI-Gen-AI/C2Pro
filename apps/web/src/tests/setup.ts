import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { server } from "@/mocks/node";

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
});

afterEach(() => {
  // Registered per test file: RTL's own auto-cleanup is installed once per worker, so a file loaded after
  // another one in the same worker would otherwise inherit its DOM.
  cleanup();
  server.resetHandlers();
});

afterAll(() => {
  server.close();
});
