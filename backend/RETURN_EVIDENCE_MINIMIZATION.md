# RETURN evidence minimization — manual rollout

> Schema/rollout guidance below describes initial installation and compatibility, not permission to replay SQL. Check the [migration index](../supabase/manual_migrations/README.md) and private execution ledger first. Never rerun an applied migration. Historical test totals are not current live-state evidence.

## Scope and compatibility

`record_rejection` still constructs exactly the same canonical payload and SHA-256
fingerprint. It sends `{}` for `original_evidence` instead of a duplicate raw payload.
Recovery and reconciliation continue comparing the original evidence supplied by
the device with the unchanged persisted fingerprint. No API/client/local-queue,
location validation, home proximity, quota, consent or ad policy changes.

Migration: `supabase/manual_migrations/2026120902_return_evidence_minimization.sql`.
Read-only preflight AND postflight:
`supabase/manual_migrations/2026120902_return_evidence_minimization_verify.sql`.

Keep the NOT NULL jsonb column and existing object constraint. The new CHECK
requires exactly `{}`. A BEFORE INSERT trigger strips raw evidence from older
Backend versions too, without touching their fingerprint or other columns. New
Backend also works with the old schema. Rollback to old Backend remains functional
after migration and cannot repopulate raw evidence. Do not undo the DB privacy guard.

## Safety

The migration holds an ACCESS EXCLUSIVE candidate-table lock and executes in one
transaction. It swaps ONLY the candidate UPDATE trigger to a temporary strict
guard: only nonempty evidence -> `{}`, with every other field exactly unchanged.
It never replaces the shared immutable function, disables triggers, grants UPDATE,
changes RLS/ACLs, or modifies attempts/reconciliation rows. Before commit it restores
the original unconditional immutable trigger and drops the temporary function.
Failure rolls back both data and DDL. Lock acquisition times out after 5 seconds;
if busy, stop and schedule a quiet window instead of disabling safeguards.

## Manual order, separately per environment

1. Confirm the recovery (2026112201) and reconciliation (2026112301) migrations
   are present. Run the read-only report using the migration owner. Confirm the
   existing immutable candidate trigger calls `guard_return_recovery_evidence`,
   is enabled, and the new guard/constraint do not exist. This migration is not
   intended to be rerun. Save the report without copying raw evidence.
2. For directly comparable hashes/counts, pause application writes and account
   cleanup during the short preflight/migration/postflight window. This is for
   verification consistency; the transaction lock and insert guard also protect
   mixed old/new Backend workers. No worker protocol change is needed.
3. Owner runs the complete migration transaction manually, first Development.
4. Run the same read-only report. `raw_evidence_count` must be 0. Candidate count,
   both digests, all attempt/reconciliation counts/digests, ACLs, RLS, previous
   constraints/indexes must be unchanged. New CHECK must be validated; insert
   guard enabled; UPDATE trigger restored to original function; helper absent.
5. Resume and deploy approved Backend later. Check normal RETURN, home rejection,
   recovery, lost-response replay and reconciliation in Development. Repeat manual
   migration and verification in Production only with separate approval.

Logical redaction is irreversible: there is no attempt to reconstruct raw evidence
from fingerprints. PostgreSQL MVCC dead tuples, WAL and existing backups may still
contain previous bytes until their normal lifecycle removes them. This change does
not purge backups, rewrite the table, add scheduled cleanup or promise immediate
physical erasure. No live DB operations are part of this implementation.

## Local validation

Run ordinary Backend unittest discovery with integration DSNs unset (no AI calls).
Run `tests.test_return_evidence_minimization`, `tests.test_return_recovery` and
`tests.test_return_reconciliation` with the existing guarded PostgreSQL fixtures:
loopback only, database exactly `test_gemini`, disposable schemas and synthetic data.
The new suite reuses the full reconciliation suite after exact migration application,
checks legacy raw inserts, fingerprint/metadata preservation, strict immutability,
recovery/replay/mutated evidence and transactional failure rollback.

Validated locally on 2026-12-09:
- Backend discovery: 1,557 tests, OK; 671 integration tests skipped with DSNs unset.
- Selected recovery/reconciliation/minimization suites on isolated PostgreSQL 16:
  80 tests, OK, no skips. The read-only report executed both before and after DDL.
- Existing fixture paths emitted a psycopg unclosed-connection ResourceWarning;
  no assertion failed. The disposable cluster was stopped after testing.
- No live schema, deployment, backups or physical client were inspected/modified.
