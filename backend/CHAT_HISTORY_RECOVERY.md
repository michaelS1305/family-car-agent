# Chat history, recovery and content retention

Local implementation, 2026-12-05. Not deployed. No live database was accessed.

## Contract and invariants

`FCA_CHAT_RECOVERY_V2=false` is the default. It is an activation gate, not a way
to roll back an activated retention/recovery policy. No AI feature flag, model,
prompt, function schema, quota or financial reservation policy is changed.

- `GET /api/chat/agent/history`: authenticated user AND current family; newest
  50 messages initially, in chronological order, opaque keyset `before` cursor
  over `(occurred_at,id)`. Every page independently enforces rolling 168 hours.
  Processing user messages remain readable. Confirmation decision replies are
  represented by their original proposal card, not duplicate conversation rows.
- The response includes server time and only proposals whose original assistant
  message occurs in that page. Both clients merge by request/role and order by
  server message sequence for timestamp ties. Refresh starts a fresh cursor chain
  so more than 50 newly arrived messages cannot leave a hole. Loaded weekly pages
  remain available; there is no overall message cap.
- Existing model-history selection is unchanged. Visual paging is separate.
- Cards have no synthetic anchors. Missing source, failed history loading or a
  source on an unloaded page never creates an artificial assistant message.
  Approval, cancellation and the existing 600-second expiration remain enforced
  by the existing business path. A late history read cannot revert a terminal
  card to pending at the same revision.
- `POST /api/chat/agent/requests/{uuid}/status` is an authenticated result query:
  no provider, budget admission, proposal preparation or business execution.
  It can update recovery bookkeeping. An absent ID is durably closed under the
  SAME user admission advisory lock as initiation. It must not be used as an
  existence probe before submitting a new request. Absent-ID creation uses the
  existing 10-per-60-seconds admission bound; known-result queries remain available.
- Terminal acknowledgments after content removal contain a recovery receipt and
  no fabricated assistant text. The client clears its exact pending record and
  refreshes weekly history. A recorded committed action is never reported as
  `closed_without_execution`.

## One-hour horizon and client compatibility

New messages and decisions persist request ID, exact payload, original
`started_at`, automatic-attempt count and Retry-After deadline before submission.
Their `recovery_protocol` is `chat-recovery-v2`. Updating retry metadata cannot
change the payload or start time. The decision fingerprint deliberately excludes
these transport fields, preserving fingerprints of historical decisions.

For existing requests the immutable server record is authoritative; retry
timestamps are not trusted. Historical rows receive `created_at + 1 hour`.
New rows receive `min(created_at, first client_started_at) + 1 hour`, preventing
an old never-received request from acquiring a fresh hour upon late delivery.
Future start times are rejected, not clamped or accepted with a grace period.
The clients calibrate new timestamps against the history response's server time.
Clock changes may require refresh; they cannot extend a server-recorded horizon.

Historical pending records without an original start are lookup-only. New
initiation without the protocol/start is rejected; results of existing IDs can
still be queried. This gate affects chat initiation/decisions only, not unrelated
app functionality. There is no legacy-client grace period after activation.

Both platforms permit at most three automatic retries after the initial attempt,
using the same ID/start/payload. The count survives restart/upgrade. Automatic
attempts wait at least two seconds and respect a longer server Retry-After;
manual attempts also respect Retry-After. Foreground entry/connectivity recovery
can resume eligible pending work. Backgrounding cancels scheduled retries.
After automatic retries are exhausted, foreground/connectivity/history-refresh
events may query the result without consuming a processing retry. A failed query
does not start a query loop. After the hour, a future local start, or missing historical start, only result
query is allowed. The Backend's existing three-processing-attempt limit and
120-second lease / 75-second processing deadline are not increased.

Pending work blocks new submissions/decisions, not reading or refreshing history.
No constant history polling or Realtime infrastructure was added. A local timer
expires visible rows even during an active session; foreground/manual/relevant
action refresh retrieves new rows.

## Safe closure and concurrency

Closure owns the request row lock. Runtime transactions now hold `FOR SHARE` on
that request through validation and commit; finalization/confirmation already
own its update lock. Therefore closure waits for an active committing transaction,
then inspects durable action/proposal evidence. Lease expiration alone is NOT
proof of safe closure. Late work rechecks processing status/ownership and fails
after a terminal closure. Locks and the existing account-deletion fences remain
in effect. Maintenance has bounded statement/lock timeouts and retries on its
next pass after rollback; it does not guess outcomes on database failure.

## Content map and cleanup

| Location | New policy |
|---|---|
| `conversation_messages.content` | Visible for 168 hours; delete rows older than 30 days, batches of 200 |
| `chat_requests.original_message` | Versioned SHA-256 UTF-8 fingerprint backfilled before nullable content; clear after 30 days |
| `chat_requests.final_response`, `error_payload` | Replace old conversation payload with content-free receipt/safe error; retain ID/state/fingerprint/FKs |
| `chat_context.context` | Reset after 30 days without activity; revision increments; do not reset while a request is processing |
| `chat_action_proposals` | Existing execution/approval evidence and business fields retained; no new evidence-retention policy |
| `chat_tool_actions` | Existing idempotency/execution evidence retained; never deleted by chat cleanup |
| `ai_provider_calls`, permits, budget periods | No changes; unknown financial obligations remain reserved |
| Mobile pending | Original text removed on access after 30 days (or unknown legacy age); retain ID/start/retry metadata for lookup; active chat also schedules age cleanup |
| Visual mobile history | Memory only; rolling weekly filtering and server reload, not another durable transcript |
| Logs | Cleanup emits only outcome/count/reason; no message text, payload or SQL-error details |

Proposal/ledger business descriptions and immutable target snapshots are execution
evidence, not a retained transcript. Their existing lifecycle remains unchanged.
Inactive family/account pending files are scrubbed when accessed; physical erasure
on an offline device, OS backups, clipboard or external provider storage is not
promised. Account/family deletion continues through its existing ordered cleanup.

The existing Backend maintenance loop runs bounded passes: at most 100 request
closures/redactions, 200 message removals and 100 inactive contexts per pass.
Old processing requests are first safely settled, then redacted; they receive no
unbounded content-retention exemption. Failed passes roll back and log a sanitized
retry signal. After downtime the next passes drain the backlog. Context revision
and request row locks fence concurrent active work. No cron/service is required.

## Migration and rollout (owner execution only)

Complete SQL: `supabase/manual_migrations/2026120501_chat_history_recovery.sql`.
It validates explicit timezone suffixes and parseability, adds indexed native
timestamps, backfills version-1 fingerprints/deadlines, permits terminal content
redaction, and installs immutable-request / timestamp compatibility triggers.
No tables or existing FK relationships are removed; RLS/table grants are unchanged.
Do not re-run the already-applied vehicle-license-plate migration.

1. Approve the local code and checks; obtain a current backup and run schema/data
   preflight in Development first. Confirm no naming collisions, missing original
   messages or ambiguous timestamp zones; inspect all active request leases.
2. Apply the new transactional migration while the activation flag is false.
   The compatibility triggers support old writers during preparation. Failure
   rolls back the entire migration; do not bypass its checks.
3. Deploy compatible Backend on every instance with the gate still false. Drain
   and stop all old workers/in-flight operations before activation. A mixed old
   writer without the new transaction lock is NOT safe for active cleanup.
4. Deliver compatible Android and iOS versions and complete full Xcode validation.
   Coordinate a short chat transition window: new weekly-history clients require
   the activated endpoint; old clients cannot initiate new chat afterward.
5. Enable `FCA_CHAT_RECOVERY_V2=true` only after steps 1–4 and owner approval.
   Verify history, source-bound cards, result query, Retry-After, and maintenance
   counters in Development. No AI call is required to verify result lookup.
6. Production rollout requires separate approval and the same coordinated order.

Before activation, rolling back compatible code leaves additive columns/triggers
usable by older writers. After activation/redaction do NOT deploy old chat code
or disable the gate as a rollback: erased text cannot be reconstructed, and old
code does not enforce the recovery horizon. Stop new chat admission operationally
and retain the compatible recovery path while diagnosing; restoration from backup
would require a separately approved reconciliation plan, not replay of old actions.

## Local verification and remaining acceptance

`tests/test_chat_recovery.py` uses a dedicated, verified synthetic PostgreSQL 17
database, the original proposal/AI migrations and the exact new migration. It
also loads the real baseline `chat_requests_state_check`. It checks pagination,
closure/late admission, immutable deadlines, production-shaped 61,354-second old
processing work, active-transaction races, rollback, post-redaction replay,
unchanged unknown financial reservation, context revision, family isolation,
source-less proposal recovery and existing business/deletion regressions.

Android tests cover durable original start/retry count, exactly three automatic
retries, restart, legacy/old/future lookup-only pending, weekly expiry, source-less
cards, encrypted-file redaction and identity fences. Swift checks cover the same
core retry/recovery behavior plus actual SQLite/file persistence, isolation and
deletion fences. Full Backend CI-equivalent suite is run locally without provider
credentials or a live database. See the final implementation report for actual
counts; opt-in database/provider tests are not misrepresented as executed by CI.

Still requires Apple Xcode compilation and physical-device acceptance of native
menus, Hebrew/RTL, VoiceOver/TalkBack, scrolling during prepend, connectivity and
foreground/background transitions, and iOS file-protection behavior. Linux Swift
core checks do not prove these device/UI behaviors. No live migration, AI call,
commit, push, build distribution or deployment was performed for this task.

## Files in this change

Backend: `chat_recovery.py` (new), `chat_service.py`, `agent_api.py`,
`agent_contracts.py` (decision transport metadata only), `models.py`, `main.py`,
`account_deletion_api.py`, `.env.example`, `tests/test_chat_recovery.py` (new),
`tests/test_main_identity.py`, and this report.

Database: `supabase/manual_migrations/2026120501_chat_history_recovery.sql` (new).

Android (`android/app/src/`): `main/java/il/fca/companion/net/ChatApi.kt`,
`net/Http.kt`, `ui/ChatViewModel.kt`, `ui/ChatPendingStore.kt`, `ui/ChatScreen.kt`,
`ui/AuthenticatedAppShell.kt`; `test/java/il/fca/companion/AgentChatTest.kt`,
`ChatStateTest.kt`, and `ChatRecoveryTest.kt` (new).

 iOS: `Sources/FamilyCarAgent/Chat/{ChatCore,ChatModel,ChatPendingDisk,ChatScreen}.swift`,
`Sources/FamilyCarAgent/Auth/{AuthAPI,EntryModel}.swift`,
`Checks/ChatChecks.swift`, `Checks/VehicleEventQueueChecks.swift`.

`Http.kt` and `AuthAPI.swift` also contain pre-existing license-plate changes;
those were preserved. The pre-existing license-plate, website-guide and
Smart Agent vehicle-selection changes remain uncommitted and were not reverted.

## Verified results (2026-12-05)

- Backend CI-equivalent: 1,463 discovered, 857 passed, 606 opt-in database tests
  skipped; no failures. The 16 opt-in PostgreSQL methods in the new suite were
  executed separately, not left untested by that skip.
- Dedicated PostgreSQL 17.11 suite: 17 tests passed (including its offline unit
  test and 10 existing business/security regression sub-scenarios).
- Android `testDevDebugUnitTest --offline`: 426 passed, zero failures/skips.
- Swift chat: 90 checks passed; Auth/Session: 316 passed; environment checks passed.
- Swift SQLite/files/offline-queue regression: passed, including pending redaction,
  stable start, account/environment separation, restart and deletion fences.
- SwiftUI syntax parse and `git diff --check`: passed. Full Apple type checking,
  CryptoKit/Security/file protection, native UI and physical-device behavior still
  require Xcode/iPhone; no simulator or device build was claimed.

The existing queue suite also explicitly reports its pre-existing limitation:
when **all** durable fence writes fail, a fresh process cannot infer that a logout
write failed. This task did not change that unrelated queue design. Chat pending
persistence failures remain fail-closed and do not authorize new work.

Local logs (ignored, not proposed for Git): `.venv/chat-v2-backend-ci.log`,
`.venv/chat-v2-postgres.log`, `.venv/chat-v2-android.log`,
`.venv/chat-v2-run-chat-checks.sh.log`, `.venv/chat-v2-run-auth-checks.sh.log`,
`.venv/chat-v2-run-vehicle-queue-checks.sh.log`.
