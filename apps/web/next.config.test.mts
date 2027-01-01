import { execFileSync } from "node:child_process";
import { beforeAll, describe, expect, it } from "vitest";

const origin = "https://c2pro.example";
const project = "/projects/project-example";
const redirects = [
  ["/changes", "/schedule/changes"],
  ["/changes/doc-example/rev-example?event=event-example", "/schedule/changes/doc-example/rev-example?event=event-example"],
  ["/schedule", "/schedule/changes"],
];
const retained = ["/schedule/changes", "/schedule/changes/doc/rev", "/schedule/milestones", "/analysis", "/budget", "/evidence", "/stakeholders"];
let results: Record<string, { status: number; location: string | null }>;

beforeAll(() => {
  // The Next testing server needs its native Node environment, not Vitest's VM/DOM.
  const script = `
    await import('next/dist/server/node-environment.js');
    const { default: nextConfig } = await import('./next.config.mjs');
    const { getRedirectUrl, unstable_getResponseFromNextConfig } = await import('next/experimental/testing/server.js');
    const [origin, project, paths] = JSON.parse(process.argv[1]);
    const rows = await Promise.all(paths.map(async (path) => {
      const response = await unstable_getResponseFromNextConfig({ url: origin + project + path, nextConfig });
      return [path, { status: response.status, location: getRedirectUrl(response) }];
    }));
    console.log(JSON.stringify(Object.fromEntries(rows)));
  `;
  results = JSON.parse(execFileSync(process.execPath, ["--input-type=module", "-e", script, JSON.stringify([origin, project, [...redirects.map(([from]) => from), ...retained]])], { encoding: "utf8" }));
});

describe("project redirects", () => {
  it.each(redirects)("redirects %s to %s", (from, to) => {
    expect(results[from]).toEqual({ status: 307, location: `${origin}${project}${to}` });
  });

  it.each(retained)("does not redirect %s", (path) => {
    expect(results[path].location).toBeNull();
  });
});
