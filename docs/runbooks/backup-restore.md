# Backup and Restore Runbook

## Purpose

Define the minimum repeatable procedure to back up and restore C2Pro data safely.

## Scope

- PostgreSQL backup and restore workflow.
- Verification checkpoints before and after restore.
- Escalation path for restore incidents.

## Procedure Overview

1. Confirm target environment and maintenance window.
2. Create timestamped backup artifact.
3. Validate backup integrity.
4. Restore into a non-production validation target first.
5. Run smoke checks and data integrity checks.
6. Promote restore to target environment only after validation sign-off.

## Notes

- Never run restore directly in production without an approved rollback plan.
- Keep tenant isolation validation in the post-restore checks.

## Automated nightly backups (pilot, plan M-4)

The pilot database has an automated nightly backup **pending activation**: the
code, the tests and the restore drill are done and reviewed, but the scheduled
service has not been switched on yet (it needs the R2 bucket and the age key in
place). Until then, the rule of the pilot runbook applies: no private documents
until there is a verifiable encrypted backup.

- Railway scheduled service (`ops/backup`): `pg_dump --format=custom`, encrypted
  with `age` to a public key, uploaded to a dedicated R2 prefix, 14-day
  retention. Service definition, variables and the orchestrator steps are in
  [`ops/backup/README.md`](../../ops/backup/README.md).
- Restore with `ops/backup/restore.sh`, which refuses any target whose database
  name is not scratch-like and any target that already has tables.
- The dump/encrypt/upload/restore cycle is exercised against a throwaway
  PostgreSQL and a local S3 stub by `ops/backup/tests/restore-drill.sh`; the last
  run is recorded in `ops/backup/evidence/`.

The manual procedure above stays valid for anything the automated service does
not cover (for example a restore rehearsal before a release window, or a restore
in an environment without Railway access).

## Gate 7 Evidence Record

Every certification bundle under `evidence/releases/<release-id>/` MUST capture:

- backup identifier
- restore run identifier
- source and validation environments
- restore operator and approver
- observed RPO and RTO
- backup integrity result
- tenant isolation verification result
- critical API smoke check result
- exceptions, follow-up actions, or waivers

Recommended artifact: `evidence/releases/<release-id>/disaster-recovery.md`.

---

Last Updated: 2026-12-30

Changelog:

- 2026-02-13: Added initial runbook scaffold for backup and restore operations.
- 2026-12-30: Automated nightly backups for the pilot (plan M-4).
