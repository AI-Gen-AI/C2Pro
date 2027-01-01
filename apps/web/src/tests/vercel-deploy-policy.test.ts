import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Vercel deploys from Git only the branches this policy allows, and main is not
// one of them: the pilot moves through the Pilot CD workflow, and production is
// not deployed from a branch. Two gates say so (git.deploymentEnabled in
// vercel.json and the ignore command), so the test reads one and runs the other
// the way Vercel does.
const appRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ignoreScript = path.join(appRoot, "scripts/vercel-ignore-build.sh");

const vercelConfig = JSON.parse(readFileSync(path.join(appRoot, "vercel.json"), "utf8")) as {
  git: { deploymentEnabled: Record<string, boolean> };
};

function ignoreBuildExitCode(branch: string): number {
  try {
    execFileSync("bash", [ignoreScript], {
      cwd: appRoot,
      env: { ...process.env, VERCEL_GIT_COMMIT_REF: branch },
      stdio: "ignore",
    });
    return 0;
  } catch (error) {
    const status = (error as { status?: number }).status;
    return typeof status === "number" ? status : -1;
  }
}

describe("Vercel Git deployment policy", () => {
  it("does not deploy main from Git", () => {
    expect(vercelConfig.git.deploymentEnabled.main).toBe(false);
  });

  it("keeps the branches the policy does allow", () => {
    expect(vercelConfig.git.deploymentEnabled["**"]).toBe(false);
    expect(vercelConfig.git.deploymentEnabled["hotfix/**"]).toBe(true);
    expect(vercelConfig.git.deploymentEnabled["release-candidate/**"]).toBe(true);
    expect(vercelConfig.git.deploymentEnabled["preview/**"]).toBe(true);
  });

  it("cancels a Git build of main, like the config does", () => {
    expect(ignoreBuildExitCode("main")).toBe(0);
  });

  it("cancels a Git build of any branch the policy does not allow", () => {
    expect(ignoreBuildExitCode("integration/journey-v1")).toBe(0);
  });
});
