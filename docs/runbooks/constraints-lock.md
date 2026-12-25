# Constraints lock check

`Constraints Lock` checks whether the Python 3.11 production constraints still resolve from `apps/api/requirements.txt`. It writes the resolver output to a temporary copy seeded from the current `apps/api/constraints.txt`, then compares the result byte-for-byte. `uv pip compile` uses pins in an existing output file as preferences, so a clean check does not update dependencies just because newer versions exist. Intentional upgrades remain a separately reviewed change. Do not use this check to make mass dependency updates.

## When it blocks

- A push to `integration/journey-v1` is blocking.
- A pull request that changes a `package.json` or a supported JavaScript lockfile (`pnpm-lock.yaml`, `package-lock.json`, `yarn.lock`, `bun.lock`, or `bun.lockb`) is blocking.
- Other branch pushes and pull requests are informational. The workflow still reports a resolver or setup failure, but that failure does not block CI.

`Install Drift Guard` remains blocking under the repository's required checks. This resolver check does not replace it.

## Updating constraints intentionally

When Python runtime dependency changes are intended, review the package changes and resulting lock diff as a separate, scoped change. Use the repository's pinned `uv` version and the same Python version and platform arguments as the verifier. Keep the constraints update limited to the approved packages, run the relevant tests and required CI, and ask G5 to review the exact final PR head. The check's seed behavior is a stability preference, not a substitute for dependency review.
