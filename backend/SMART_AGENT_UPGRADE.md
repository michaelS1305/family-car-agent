# Smart agent upgrade — local implementation, disabled pending review

Worktree: `family-bot-agent-smart-agent-upgrade`; branch `codex/smart-agent-upgrade`.
Base: `e001df5928355c7bc9a676587b2a2fad56a6f17e` (develop at isolation).
No commits, paid model calls, live database changes, deployment, signing or release builds.

## Implementation

`SMART_AGENT_ENABLED` defaults to **false**. Model remains `gemini-3.1-flash-lite`;
existing provider permits, deadlines, concurrency and request/action ledger remain.
When enabled, legacy model writes return `STRUCTURED_CONFIRMATION_REQUIRED`.
Only the separate authenticated decision endpoint can execute upgraded actions.

Read tools: family-safe profile, active vehicle details/state, latest recorded
session, filtered/paged usage, deterministic complete-range analytics, reservations,
complete availability/free intervals, maintenance and its unchanged reminder policy,
and reviewed support catalog. Pages are capped at 50. Analytics is limited to one
calendar year; availability to 30 days. Completeness guards fail closed: 50,000
records, 500 aggregate output groups, five-second SQL statements and three-second aggregate processing. Alternatives transmit at most 50 intervals with an explicit has-more flag after complete availability computation. No
sampled data is labeled complete. A local 5,000-session aggregate completed in
88–160 ms; this is synthetic evidence, not a Production-volume guarantee. Existing
family/session indexes are retained; only proposal lifecycle indexes are added.

Dates use server-owned original request creation time, Asia/Jerusalem, nearest
weekday and Sunday-start weeks. Calendar day/week/month/year intervals are
resolved deterministically. Exact source spans are required. Unsupported or
ambiguous phrases require clarification; DST gaps and repeated hours are rejected.
Proposal edits preserve unchanged absolute dates and supersede the old UUID/revision.
Model-supplied timestamps never become authoritative proposal evidence.

Reservation create/update/cancel remains owner-only. Maintenance create/update/
complete/delete reuses the existing family-creator permissions and functions.
No changes to TAKE/RETURN, Recovery, Reconciliation or reminder scheduling.
Maintenance completion dates/deleted records are explicitly unavailable; possession
is not driving, and redundant TAKEs are not counted as additional sessions.

## API

All routes use existing JWT authentication and server-resolved user/family scope:

- `GET /api/chat/agent/capabilities`: `protocol=agent-proposals-v1`, `enabled`,
  `confirmation=structured_user_decision`, `proposal_ttl_seconds=600`,
  `max_active_proposals=1`.
- `POST /api/chat`: existing `request_id`, `message`, plus optional
  `agent_protocol=agent-proposals-v1`. Existing response envelope is preserved;
  upgraded replies include `proposals`.
- `GET /api/chat/agent/proposals`: latest 30 authoritative proposal states in
  chronological order; bounded account-scoped expiry maintenance.
- `GET /api/chat/agent/proposals/{UUID}`: one authorized proposal state.
- `POST /api/chat/agent/decisions`:

```json
{"protocol":"agent-proposals-v1","request_id":"UUID",
 "proposal_id":"UUID","revision":1,"decision":"approve"}
```

`decision` is exactly `approve` or `cancel`; extra identity/execution fields are
rejected. Proposal response: `proposal_id`, `revision`, `state`, `expires_at`,
`presentation` with authoritative `title`, `lines`, details and previous snapshot.
A decision reply retains the chat envelope and adds `action_result` and `proposals`.
Cancelled/expired/superseded proposals never execute. Changed permissions/targets
require a new proposal. Product write, terminal proposal, action ledger and final
request response commit together. Lost acknowledgments replay the saved response.
An existing committed request remains readable when the flag is disabled; new
upgraded operations return 503. A committed proposal is recovered without a second
model call after its originating response is lost.

Lock order uses the existing identity/family/request/proposal/reservation/target
order. Account deletion identity fences and FK cascades cover the new records.
No direct client database access; RLS enabled, no client policies, anon/authenticated
privileges revoked. Backend service_role requires the existing public-schema USAGE
and bypass-RLS privileges; verify actual deployed role before application.

## Mobile durability and confirmation UI

Both apps persist request UUID, original message, protocol and exact decision
before transport. Authentication refresh retries the same request. Uncertain
responses remain recoverable after restart. Unsupported/mixed-node 404/422 on an
upgraded write is uncertain, not evidence that nothing executed. No silent retry
using the legacy mutation protocol. Account/family switches fence late callbacks.

Android: separate private SQLite database with encrypted AES-GCM payloads using
AndroidKeyStore, authenticated package/account/family context, FULL synchronization,
secure_delete and transactional tombstones. App backups remain disabled. Completed
account deletion alone erases that account and fences late writes; logout retains
pending requests. Tests exercise native SQLite and AES-GCM with a synthetic key;
hardware AndroidKeyStore requires device acceptance.

iOS: atomic backup-excluded protected pending files under the existing queue
storage directory, serialized by `VehicleEventQueue.withAccount`. Full file and
directory synchronization; exact acknowledgment required for removal. Authoritative
account deletion removes only its environment/owner files under the existing
cleanup fence. No entire database deletion or device identity reset. Real Linux
SQLite/file tests run the production store; iOS Data Protection needs Apple runtime.

Approved UI: inline assistant-style proposal cards, existing adaptive colors,
18-point corners, authoritative vehicle/date/weekday/time/details, vertically
stacked Approve/Cancel actions, accessible text and RTL-compatible alignment.
Only the exact executing card shows progress; terminal state comes from Backend.
No modal or chat redesign. New checks are included in existing runners; no CI
workflow changes. Xcode/SwiftUI compilation and physical accessibility review are
still required before release approval.

## Support catalog

Owner-approved temporary exclusions: conflicting iPhone setup and automatic-booking
instructions route to the existing Support Center/contact page with no invented
steps. Website files are untouched. `tools/build_agent_support.py` generates the
versioned catalog with reviewed source hashes; `--check` detects drift. Guide-only
entries provide titles/links rather than unsupported instructions. Regenerate and
review after the owner's updated guides land; Backend catalog deployment needs no
mobile rebuild. No arbitrary URL fetching, RAG, vectors or paid knowledge service.

## Local verification

- 100 focused Backend contract/chat/authenticated-route tests passed.
- 115 existing auth/deletion/reservation/capacity tests: 86 passed, 29 skipped
  because their separate integration configuration was not supplied.
- Exact additive migration ran in disposable PostgreSQL **16**, Unix socket only,
  TCP disabled, synthetic predecessor schema/data. Target/database/socket/port are
  verified before SQL. 22 dedicated integration tests passed, including concurrent
  approval/preparation, full helper mutations, permissions, 600-second expiry,
  deferred-commit rollback, deletion locking/cascades, disabled-result replay,
  complete pagination/analytics and immutable-date revision.
- This does not claim a full Supabase deployment or the complete external Auth
  deletion worker lifecycle was executed. PostgreSQL 17 parity remains a release check.
- Swift chat: 72 checks passed. Auth: 316 checks passed plus environment checks;
  provider identities mocked. Real SQLite/file queue and deletion tests passed.
- Android Development debug compilation passed using synthetic config only.
  Targeted chat/account/auth/entry/storage run: 39 tests, zero failures/skips.
  Verified pinned Robolectric SDKs 35/36 reused locally; offline test JVM, no runtime
  downloads. No IPA, signed APK, AAB or release artifact generated.
- Swift synchronization suite passed all 29 reported groups, including Native RETURN,
  Recovery/Reconciliation, migration, rollback, ordering and account-deletion fencing.

## Evaluation plan — not authorized to execute paid calls

60 synthetic cases and a fixture template are under `tools/agent_evaluation_*`.
They cover Hebrew/English, multi-turn edits, authorization, pagination, analytics,
maintenance, support, ambiguous dates and lost acknowledgments. Record correctness,
tool selection, clarification, grounding, latency, token counts and estimated ILS.
`agent_evaluation_budget.py` supplies a durable pre-call reservation gate: Development
only, fresh reviewed price/FX quote, complete input byte upper bound, output/thinking
bound, 2x reserve, maximum total 5 ILS, no refund for uncertain calls. It performs
no provider calls. Before any paid evaluation, the owner must approve the actual
procedure/rates, synthetic Development setup and the adapter binding every model
round to that gate. Do not add paid calls to CI or reuse a new budget file to reset spend.

## Deployment and rollback (separate approval required)

1. Review SQL and verification queries; validate PostgreSQL 17/service-role parity.
2. Owner applies `2026112901_agent_proposals.sql` and verifies grants/constraints.
3. Deploy compatible Backend to **all** workers with SMART_AGENT_ENABLED=false;
   drain reservation-only workers before enabling any new action type.
4. Complete Xcode/physical-device and approved synthetic Gemini evaluation; release
   compatible mobile apps. Old read/chat contracts stay compatible.
5. Enable only after explicit approval and end-to-end confirmation/retry testing.
6. Rollback: disable initiation, retain compatible decision readers/finalizers and
   schema while durable proposals/actions need recovery. Do not roll back to old
   workers that cannot interpret maintenance ledger actions. Do not drop new tables.

## Remaining review/acceptance limits

Apple runtime compilation, iOS file protection, Android hardware keystore,
VoiceOver/TalkBack, large text/RTL appearance and real suspension need device/CI
acceptance. Paid model quality/latency has not been measured. SQL tests use a
relevant synthetic predecessor schema, not a Production clone. The evaluation
adapter has deliberately not been connected to a paid provider. Keep the feature
disabled until these release gates and owner review are complete.

Existing queue test limitation: if every durable authorization-fence write fails,
a fresh process cannot infer the failed logout. This existing limitation is not
reported as fixed by the agent changes.

## Exact changed-file inventory

- `android/app/src/main/java/il/fca/companion/net/ChatApi.kt`
- `android/app/src/main/java/il/fca/companion/net/Http.kt`
- `android/app/src/main/java/il/fca/companion/ui/AuthenticatedAppShell.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatPendingStore.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatScreen.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatViewModel.kt`
- `android/app/src/main/java/il/fca/companion/ui/EntryActivity.kt`
- `android/app/src/test/java/il/fca/companion/AgentChatTest.kt`
- `backend/AGENT_MIGRATION_VERIFICATION.sql`
- `backend/SMART_AGENT_UPGRADE.md`
- `backend/agent_analytics.py`
- `backend/agent_api.py`
- `backend/agent_contracts.py`
- `backend/agent_evaluation_budget.py`
- `backend/agent_proposals.py`
- `backend/agent_reads.py`
- `backend/agent_runtime.py`
- `backend/agent_support.py`
- `backend/agent_support_catalog.json`
- `backend/agent_time.py`
- `backend/ai_service.py`
- `backend/chat_service.py`
- `backend/main.py`
- `backend/models.py`
- `backend/tests/local_agent/reset.py`
- `backend/tests/local_agent/start.sh`
- `backend/tests/test_agent_catalog.py`
- `backend/tests/test_agent_foundation.py`
- `backend/tests/test_agent_postgres.py`
- `backend/tests/test_main_identity.py`
- `backend/tools/agent_evaluation_cases.json`
- `backend/tools/agent_evaluation_fixture.json`
- `backend/tools/build_agent_support.py`
- `ios/Checks/ChatChecks.swift`
- `ios/Checks/VehicleEventQueueChecks.swift`
- `ios/Checks/run-account-deletion-checks.sh`
- `ios/Checks/run-vehicle-queue-checks.sh`
- `ios/Sources/FamilyCarAgent/Auth/AccountDeletionCleanup.swift`
- `ios/Sources/FamilyCarAgent/Auth/AuthAPI.swift`
- `ios/Sources/FamilyCarAgent/Auth/EntryModel.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatCore.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatModel.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatPendingDisk.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift`
- `supabase/manual_migrations/2026112901_agent_proposals.sql`
