# Native Push Backend

Current protocol with historical rollout records explicitly labeled below. Enable flags default off in code; live settings and delivery are not established here.

## Configuration

Use the names-only [environment catalog](../docs/ENVIRONMENTS.md#native-push).
Development has its own cohort. Production Android and iOS use the shared
Production cohort behind the historical `NATIVE_PUSH_IOS_PROD_*` names.
Production Android package is `com.familycaragent.app`; Development is
`il.fca.companion.dev`. Trusted configuration validates the matching Supabase,
Firebase and platform identities. No cross-environment fallback is permitted.

Firebase App ID is not independently verifiable in the existing request protocol:
neither an environment variable nor a client claim authenticates it. Supabase JWT
verification, installation ownership, expiring challenge proof, generation and
revocation remain required. App Check is not introduced here.

Package restrictions protect this sender's requests, not the whole Firebase IAM
boundary. Both service accounts still have project-level sending authority and a
compromised credential can send outside this code without the restriction. The
server cannot introspect a token's package locally: FCM enforces it at send time.
Offline tests model that contract; an approved Dev/Production device test remains
necessary. Registration mismatch must not become ACTIVE because no valid challenge
is delivered. Preserve opaque refresh payloads and authenticated detail fetching.

No credentials belong in this repository. All instances serving an environment
must use identical project/key configuration. Do not change keys in place or
reuse a key identifier for different material. This version supports one key
cohort: revoke existing installations before changing keys and re-register.
Registration detects active-cohort drift and fails closed. A future seamless
key rotation/key ring is not implemented. Preserve old keys until revocation is
complete; do not silently discard ciphertext or fingerprint uniqueness.

Credentials are loaded only by the enabled runtime provider, never by tests.
Project/type/token-endpoint checks precede signing; OAuth uses the Firebase
Messaging scope, a one-hour RS256 assertion and a cached short-lived token.
Requests have 3-second connection and 5-second read timeouts, no redirects,
implicit HTTP retries or environment proxy inheritance. No Firebase SDK added.

## Authenticated API

All paths below are under `/api/native-push`, Bearer-authenticated through the
existing `get_current_user`. Owner/family IDs cannot be supplied. Responses are
`Cache-Control: no-store`. Invalid bodies are sanitized by the application's
validation handler; tokens/nonces are never reflected. Configuration failure is
503 `NATIVE_PUSH_UNAVAILABLE`; invalid body is 422 `INVALID_NATIVE_PUSH_REQUEST`.
The iOS cancellation-only capability endpoint described below is the explicit
exception to Bearer authentication; it cannot read data or register installations.

### POST /registrations

Body: `installation_ref` (UUID4), `request_id` (UUID4 idempotency key),
`platform` (`android` or `ios`), `token` (20–4096 restricted ASCII characters).
Project is server configured, not a request field.

202 body uses `code`:
- `CHALLENGE_PENDING`, with `challenge_ref`, `expected_generation`, `expires_at`.
- `CHALLENGE_EXISTS`, with existing `challenge_ref` and `status` for an idempotent request.
- `REGISTRATION_UNAVAILABLE`, `RATE_LIMITED`, or `INSTALLATION_LIMIT` for refusal.

Clients must inspect `code`, not interpret 202 as activation. No nonce is
returned over this API. The worker sends a random 256-bit nonce to the candidate
FCM token; lifetime is two minutes. Duplicate request IDs cannot retarget a
challenge. A new request cancels and erases the previous pending challenge.
Limits: 20 lifetime installation references per owner, five pending challenges,
ten new challenges per ten minutes, five confirmation guesses, three send
attempts. Terminal rows preserve rate/idempotency evidence. Reuse an owned
installation reference rather than creating unbounded references on reinstall.

### POST /installations/{installation_ref}/confirm

Body: `challenge_ref` (UUID4), `nonce` (43 base64url characters).
200 `ACTIVE` with `generation`, or `REGISTRATION_UNAVAILABLE`.
Constant-time nonce verification, live identity/family checks, owner locks,
installation locks and a fingerprint activation lock guard the transition.
An active token is never transferred to another installation/account implicitly.
Only successful proof activates the token. This proves token receipt/control,
**not physical-device identity**. Success increments generation and erases all
challenge material. An already consumed challenge only returns current activation
status if its activated generation is still current; it never reactivates.

### POST /installations/{installation_ref}/revoke

Body: `expected_generation` (positive integer).
200 `REVOKED` if the current owned generation was revoked; otherwise
`REGISTRATION_UNAVAILABLE` (also for absent/foreign/stale references).
Revocation increments generation, erases token material and cancels pending
challenges. A delayed logout cannot revoke a newer generation. Account switch
must revoke under the old authenticated owner, then register a new reference
under the new owner. The backend does not infer a transfer from a shared token.

## Vehicle producer and the approved loss tradeoff

Only newly admitted **fast** `opened` and `returned` effects enter the producer.
It rereads the persisted accepted source event, excludes future/expired sources,
sets expiry to source `occurred_at + 5 minutes`, excludes the actor and snapshots
active installations of current family members. A unique source/type key prevents
duplicate outbox records. Replay/reconciliation never calls this as eligible work.

The existing vehicle transaction owns commit. A nested PostgreSQL SAVEPOINT
contains event and delivery inserts together. Recoverable statement-local
data/integrity, missing optional push objects/privileges and lock/statement-timeout
errors roll back only that savepoint. Recovery is accepted only with an open
connection still INTRANS. Serialization/deadlock/connection errors, failed
savepoint recovery, business errors, deadline exceptions and outer COMMIT errors
propagate normally. No change to vehicle receipts, sequence or projection logic.

**An isolated outbox failure may permanently lose the notification.** The event
is not backfilled by retry or reconciliation. This intentionally prioritizes
vehicle availability; it is not guaranteed delivery. A structured error records
only the operation, SQLSTATE and notification-loss flag, not SQL exception text,
tokens, nonces or notification content.

Companion's `device_api.run` and CarPlay's `apply_carplay_transition` enclose the
pool commit with `commit_boundary`. A wakeup is issued only for successful outbox
work after the connection context commits. Outer failures discard the signal.
Other internal callers can omit the hint: committed work is recovered by polling.
Do not enclose these ingress helpers in a new hidden outer transaction.

## Dispatcher

The Supervisor owns one persistent Python child, launched with
`sys.executable -B -m native_push_process --serve` (no shell, no inherited DB
sockets). Only the child owns its lazy direct psycopg connection. A healthy
connection survives completed passes; there is no periodic rotation or SQL
heartbeat and no change to the general Backend pool.

Composes with the account-deletion lifespan. The existing serial loop retains
its five-second idle interval and post-commit wakeup hints. Each pass handles at
most one challenge and one delivery, with the original reminders, claims,
finalization and cleanup ordering. A wakeup requests one full pass (WAKE).
On ordinary RUNs the child checks the durable queue even if a hint was lost.
A single read on the idle connection checks unfinished work and, when enabled,
the same reminder candidates used by the scheduler. The read runs in its own
implicit transaction and restores the connection mode. A positive result only
requests the normal locked processing path. Invalid date data falls back to
that path so unrelated deliveries can proceed. Future retries and active leases
can conservatively trigger full passes even before their due time.

Startup, reconnect, a preceding claim or challenge, a full history deletion
batch and the first pass at or beyond the 120-second monotonic deadline all
bypass the read. The deadline bounds deferred inactive history cleanup during
healthy polling. Expiry, pending work and uncertain lease handling remain on
the fast path. No new timer is started. Configuration and FCM are created/closed per pass. OAuth
state is not retained between passes. A changed parent environment retires the
old child before starting another, preventing stale environment configuration.

The bounded pipe protocol uses READY, RUN/WAKE, DONE and STOP, a child-generation ID
and a separate increasing round ID. There is one active RUN and no work queue.
A monotonic 20-second deadline includes startup, READY, IPC, database/provider
work, finalization and cleanup. A separate child control reader detects parent
EOF even during blocked work; an independent condition-based watchdog enforces
the same absolute deadline. Watchdog state is synchronized by round and never
holds its lock during pipe or provider I/O. An old deadline cannot expire a new
round. Malformed, duplicate or stale messages fail closed. Incidental stdout,
stderr and exception text are not forwarded to logs. Diagnostic channels are
fresh for each round and cleared in the child afterward.

Shutdown of an idle child requests STOP and allows up to one second for cleanup.
Active shutdown/deadline uses terminate, at most one second to observe exit,
then kill and at most another second. If process creation itself has not
resolved, a bounded additional reap wait is followed by quarantine; a late
spawn is killed. A replacement is never allowed without confirmed exit.
Quarantine is permanent for that Supervisor. OS scheduling/termination failures
remain operational incidents, not proof that a child stopped.

Each operation keeps its original transaction boundary: no transaction spans
provider calls or the wait between passes. Connect/statement/lock limits remain
3s/3s/1s, SET LOCAL remains transactional, and `prepare_threshold=None` avoids
named prepared state on a transaction pooler. Broken/non-idle connections are
discarded; a propagated pass failure retires the child. Existing handled
operation failures retain their original behavior. A later independent
operation may reconnect, but failed/ambiguous work is never replayed by IPC.
DONE is emitted only after resource cleanup and an idle/closed DB boundary.
A terminated client does not instantly cancel server-side SQL: existing
statement timeouts also bound release of locks on that server.

Lost DONE, unknown commit or a possibly submitted provider send is not a retry
instruction. Existing lease recovery remains authoritative: expired delivery
leases become terminal uncertain, and expired challenge leases remain
confirmable until expiry but are not resent. The wire/proof protocol is unchanged.

`native_push_process.py` and the focused process, persistent-process and
connection tests document the executable contract. Tests use local subprocesses
and disposable loopback PostgreSQL, not live push providers. Render subprocess
support, total web-worker memory, pooler idle/disconnect behavior and termination
grace require deployment verification. An accelerated local soak does not
replace a continuous one-hour local stability run before release. The earlier pre-optimization
local run covered 3,601 seconds and 711 passes with zero failures, one child
and one DB connection, with no resource leaks observed. Monitor Production for
a full 24 hours after deployment; local results do not replace live monitoring.
No new dependency,
service, configuration setting or database migration is required.

PostgreSQL `FOR UPDATE SKIP LOCKED` claims and UUID leases coordinate processes.
Leases last 30 seconds. Membership, live auth/deletion state, actor exclusion,
installation status/generation, project and expiry are checked immediately before
send and generation/membership again before recording completion. Provider calls
are outside all DB transactions. No locked database transaction waits for FCM.

Explicit 429/500/503 responses permit bounded exponential backoff, respecting
Retry-After and the original expiry. At most four notification send attempts.
FCM gets only remaining TTL (and original APNs expiry). Transport ambiguity or a
crashed delivery lease is terminal `transport_uncertain`, never blindly replayed.
Challenge retries are bounded and contain the same challenge, not a visible
business notification. Invalid-token responses invalidate only the matching
current installation generation. FCM `accepted` is not phone delivery.

### NP-01: opaque business refresh protocol

Business-event FCM application data is exactly:

```json
{"kind":"refresh","version":"1"}
```

No event/type/reference, vehicle, family, user, installation, generation or
timestamp is included in that data. It contains no credential or authorization
capability. The FCM routing token and provider TTL/APNs expiration remain in the
transport envelope, not application data; original-event expiry is still enforced.
The separate registration challenge protocol above is unchanged: its short-lived
one-time nonce proves token control and is not a reusable detail-access credential.

Client protocol (see native component documents; mocked tests do not prove device delivery):

1. Treat a supported refresh hint only as a request to refresh, never as a
   notification body or evidence that a particular event occurred.
2. If signed out or locally revoked, discard it. Use only the current account's
   Bearer session, never a saved previous owner's credentials. Capture local
   account/family/installation generation and discard any fetch result if that
   identity changes before display. Account switching still requires old-owner
   revoke and a new installation reference.
3. Fetch the installation-bound events endpoint below. Display details only from
   its freshly authorized result, never infer a take/return from the hint alone.
4. On denied, unavailable or failed fetch, do not display event details from old
   caches or fabricate a notification. Normal foreground refresh remains possible.
5. Coalesce hints and deduplicate fetched event_ref by account/installation;
   discard fetched items past expires_at. No event ID/expiry is in the push itself.
   Each independent refresh starts at page one, including after restart or
   connectivity restoration. Persisting display deduplication and stable local
   notification IDs is future client work, not exactly-once display assurance.

### Installation-bound event fetch (implemented)

`GET /api/native-push/installations/{installation_ref}/events`

Bearer authentication and `expected_generation` (positive integer) are required.
Optional `limit` defaults to 20 (1..50); `cursor` is a previously returned public
event_ref. Returns `items`, `has_more`, `next_cursor` with `Cache-Control: no-store`.
Each item has only `event_ref`, `type`, `occurred_at`, `expires_at`, `actor_name`,
`vehicle_ref`, `vehicle_name`. Names are current authorized names, not snapshots.
No internal IDs, tokens or provider diagnostics are returned.

One transaction revalidates live identity/deletion, current family and owned
active installation/project/generation. Identity -> family -> user/installation
locking coordinates deletion/revocation. The recipient delivery must match that
installation/owner/generation; actor must be live, non-deleting and in the same
family; vehicle must belong to that family. Actor cannot be recipient. Only
pending/complete events with expires_at strictly greater than database time are
returned. FCM delivery status is deliberately not an authorization condition.
Foreign/missing/revoked/stale installations share NATIVE_PUSH_ACCESS_DENIED (403).
Existing missing/deleting identity errors remain unchanged.

Order is `(occurred_at DESC,event_ref DESC)`. Cursor lookup uses the same scope
and expiry predicates; foreign/missing/expired cursors return the same sanitized
INVALID_NATIVE_PUSH_CURSOR (422). Restart at page one after this error. Cursors
are page continuations, not durable watermarks or snapshots. Repeated first-page
fetching recovers late commits/out-of-order events while eligible. No read ACKs.
Multiple devices have independent recipient records; new installations and new
generations do not inherit old-generation events. Five-minute eligibility is
unchanged; seven-day operational retention does not extend notification access.

Normal vehicle/history APIs remain unchanged:

- `/api/car/history` exposes authenticated family-scoped active/recent sessions
  with session_ref, names and start/end times, but is not an exact notification
  event inbox. Its service passes the authentication-time family snapshot to a
  separate database read; unlike `/api/vehicles`, it does not repeat live identity
  validation inside that read. It is not designated as the strict refresh path.
- Revoking a push installation does not revoke its owner's Bearer session.
  Normal vehicle APIs still authorize accounts. The new events endpoint additionally
  requires the owned active installation/generation and denies revoked references.

An authorization change can still race a submitted FCM request. The remaining
in-flight message contains only the fixed hint, not event details. Delivery timing
can still reveal that a refresh was requested; it is not an anonymity guarantee.
Every subsequent detail read must independently authorize the current account.
Data-only FCM does NOT guarantee delivery, background execution or notification
display on Android or iOS. Background restrictions/APNs setup and meaningful
notification display after a secure fetch require separately approved device QA.

### Seven-day retention and security exceptions (implemented)

Cleanup runs incrementally after each successful pass. NATIVE_PUSH_CLEANUP_BATCH
defaults to 50 and clamps to 1..100 per statement. SKIP LOCKED, 250ms lock and 2s
statement limits avoid waiting unnecessarily on admission/dispatch. Expired
pending challenges without a live lease have secrets erased. Expired delivery
leases become uncertain; expired queued work becomes terminal. Terminal deliveries
are deleted only seven days after the later of updated_at and event expiry.
Events are deleted only seven days after expiry AND once no deliveries remain;
deleting children first avoids an unbounded FK cascade. Event schema has no
terminal timestamp, so expiry is the approved retention anchor for empty events.
No active lease is deleted. Cleanup is automatic only while enabled and running;
sleep, backlog, provider stalls or shutdown can delay it. It is not a wall-clock
erasure SLA and does not extend fetch eligibility.

Security exceptions: terminal challenge metadata stays indefinitely while its
account exists because `(user_id,request_id)` prevents replay indefinitely today;
deleting it at seven days would silently weaken that guarantee. Its secret fields
are erased. Active installations/tokens and revoked/invalid/pending installation
ownership/generation tombstones are never deleted by cleanup, preserving lifetime
quotas and preventing ownership reuse. Existing account/source-event FK cascades
still apply. Key-ring rotation and throughput tuning remain separate work.

## Operator review before Dev activation

1. Keep the feature disabled until local tests and this protocol are reviewed.
2. Verify P2 applied only to the intended environment; no application migration.
3. Provision separate random encryption/fingerprint keys externally and configure
   the exact Dev project and service-account file; least-privilege FCM IAM.
4. Review data-only client handling and account-switch/revoke requirements before
   enabling end-to-end UI delivery. iOS APNs setup remains a separate task.
5. In a separately approved live test, verify challenge receipt, activation,
   rotation/revocation, TTL, error telemetry and Render restart recovery.
6. Prod requires separate schema/role/Firebase verification and explicit approval.

No live FCM/Render/Supabase calls, credential inspection or application deployment
are performed by this implementation's validation.

## Reservation and maintenance reminders (local implementation, manual rollout)

Apply `supabase/manual_migrations/2026101901_native_push_reminders.sql` manually
to the separately verified Dev database **before deploying this backend** (the
maintenance API now reads `completed`). Run the adjacent read-only verification
SQL. Do not execute migrations at application startup. Existing vehicle events,
their composite source FK, five-minute TTL, table ownership/RLS and backend-only
Native Push ACL remain intact. No default privileges or policies are changed.
`completed=false` is additive for existing maintenance rows; existing clients'
PUT requests preserve it. The original migrations are unchanged. Prod is not
verified or activated by these instructions.

`NATIVE_PUSH_REMINDERS_ENABLED=true` is an additional, default-off rollout gate;
`NATIVE_PUSH_ENABLED=true` is still required. Install the updated Android client
manually before device testing. Old clients safely ignore unknown reminder types.
Disabling the reminder gate stops new scheduling and suppresses reminder fetch /
delivery, without altering TAKEN/RETURNED behavior. It does not revoke already
displayed notifications. No new Firebase credentials or dependencies are needed.

### Timing and recipients

* Reservation: one elapsed hour before the Jerusalem-local stored `start_time`.
  Stored timestamps have no offset; PostgreSQL `AT TIME ZONE 'Asia/Jerusalem'`
  resolves them. The current reservation `user_id` is its creator/recipient.
  Late creation or delayed workers catch up on the next pass while start is still
  in the future; at/after start there is no reminder. Changes to start, vehicle or
  owner define a different occurrence; returning to the same tuple does not send
  another reminder. End-time/description changes do not create another reminder.
* Maintenance: the **previous Jerusalem calendar day at 09:00**, not a fixed
  24-hour offset. This is an explicit engineering choice because maintenance has
  only a DATE, no appointment time. Catch-up ends at midnight starting the due
  date; same-day/past-date creation is not reminded. The permanent administrator
  is `families.created_by_user_id`; `parent`/`child` are not administrative grants.
  A new date/vehicle/admin defines a different occurrence. Marking completed or
  deleting (the existing cancellation operation) prevents future fetch/send.
* On ambiguous/nonexistent DST wall times, PostgreSQL's standard-time resolution
  applies. The legacy storage cannot distinguish repeated-hour folds; no new
  timestamp interpretation is written back to reservations. Calendar dates are
  never treated as UTC dates. A future offset-aware booking contract is separate.

The existing worker polls authoritative source rows; no business mutation calls
FCM or inserts reminder work. Durable source data plus a database occurrence
unique key survive restart; a nonblocking advisory lock bounds one scheduling
pass to 50 sources. Event + installation-generation deliveries commit in one
independent transaction. A scheduler error rolls back that transaction, emits
only `native_push_reminder_schedule_failed`, and cannot roll back the reservation
or maintenance transaction. Subsequent polls retry. Cancellation/rescheduling
racing the producer is checked against the live source at send and inbox read.

The first eligible pass with an active installation creates an event with expiry
`min(created time + 5 minutes, source start/due-date midnight)`. This deliberately
retains the existing short-lived inbox/Android dedup protocol. Once produced, an
occurrence is not reissued after delivery failure, expiry, new registration or
generation rotation. Cleanup's seven-day retention exceeds every catch-up window,
so deleting old outbox rows cannot replay a still-due occurrence. No guarantee of
delivery is made: Render sleep, backlog (one delivery/pass), OS restrictions or
offline clients may lose reminders. A sleeping Free instance is not a reliable
alarm clock. No external scheduler or always-on infrastructure was introduced.

### Secure content and client behavior

FCM stays exactly `{"kind":"refresh","version":"1"}`. The existing authenticated,
installation/generation-bound GET inbox adds `reservation_reminder` and
`maintenance_reminder` types with `scheduled_for` (offset-aware ISO instant).
Existing event fields are unchanged; no source ref, description or business data
is sent over FCM. Android formats the returned date/time in Jerusalem and reuses
the same permission/channel, account fencing, deduplication and notification path.
The Android inbox contract is distinct from the iOS authorized rich-alert path
described below; the retired Web client is not a current delivery target.

Send and fetch both require live account, family, installation owner/generation,
active vehicle, unchanged source ownership/date and active/uncompleted source.
Maintenance additionally rechecks the current creator. Installation revocation
or account switching cannot authorize a detail fetch with an old identity.
An authorization/source change **after** an authorized response can still race
local display; opaque in-flight FCM carries no sensitive data and cannot cancel
an already displayed notification. Device QA must exercise these boundaries.

Maintenance gains idempotent creator-only
`POST /api/vehicles/{vehicle_ref}/maintenance/{maintenance_ref}/complete` and an
additive `completed` boolean on list/create/update responses. Editing never
reopens completed work; create a new item for a new treatment. Existing DELETE
continues to cancel/remove the item. Android exposes completion in the existing
maintenance editor, waits for server confirmation and refreshes with the existing
owner/family guards. Errors are local, with no automatic mutation retry.

### Local verification and deployment limits

The reminder integration tests require an explicitly supplied loopback
`GEMINI_TEST_DATABASE_URL` ending in `/test_gemini`. They create/drop isolated
schemas, use the existing P2 DDL and the new migration (schema / local executor
substitution only), and never contact cloud services. The new migration must
still be reviewed against actual Dev catalog/default ACL before manual execution.
Check application logs for sanitized scheduler failures after activation; malformed
legacy timestamp text or a large source scan hitting the 3s statement deadline
can prevent a pass. No claim of indexed large-scale scheduling throughput or
physical-device reminder reliability is made by local tests.


## iOS cancellation capability

Development identity is `com.familycaragent.app.dev`, Apple team `<configured-apple-team>`.
The previous XTool-prefixed application is a different installed identity and
Keychain namespace. Updating signing does not migrate its login or pending
revocations. Do not promise session preservation across this Bundle ID change.

### Registration and cancellation

Before registration, the client durably stores a new UUID and 256-bit random
cancellation secret in a separate device-only, after-first-unlock Keychain item.
`POST /ios/installations/{ref}/prepare` uses the normal JWT and records only a
domain-separated SHA-256 digest. It cannot attach to an existing installation.
Then the existing registration/challenge/confirm protocol proves token receipt.
The secret never authorizes reads, activation, other installations or vehicle APIs.

`POST /ios/installations/{ref}/cancel` uses this cancellation capability instead
of a JWT; no authentication token is retained for deferred logout cancellation.
It terminally revokes all token generations and pending challenges for that iOS
installation, even if cancellation precedes registration. Tombstones remain.
Owner transaction locks serialize registration, confirmation and cancellation.
New iOS authorities are limited to 10 per user per 10 minutes, including revoked
rows, and at most 20 non-revoked authorities (prepared authorities included).
iOS installation admission excludes only terminally revoked iOS rows. Android
still counts all installation rows, exactly as before; therefore accumulated iOS
tombstones can still count against a subsequent Android registration quota.

Logout succeeds after durable retirement OR confirmed server cancellation of
all known authorities. If both fail, explicit logout keeps the login and reports
an error with retry instructions. Offline retirement is retried on connectivity
or foreground activity, including after process restoration. iOS scheduling is
not guaranteed while terminated/force-quit; the accepted offline revocation window
lasts until cancellation actually reaches the server. Already handed-off rich
notifications cannot be recalled. Delivered notifications are removed locally
where possible. Invalidated sessions are not refreshed merely for cancellation.
If Supabase/Apple has already invalidated the session, account access is blocked
even when both persistence and server cancellation fail. In-memory cancellation
is retried while the process remains available; a crash before durable storage
or confirmed cancellation can leave the server registration active. This residual
risk is explicitly accepted; an invalid session is never restored for retry.

### Rich content and provider boundary

TAKE/RETURN: authoritative actor name and vehicle display name.
Reservation: vehicle and scheduled start, plus authoritative end when available.
Maintenance: vehicle, date and description when available.
Missing mandatory names/timing suppress content rather than inventing it.
The existing eligibility checks, outbox, retries and generation fences remain.
APNs alerts use development topic, priority 10 and bounded lifetime (at most 120s);
registration challenges are silent priority 5 with content-available. Silent
challenge delivery is not guaranteed by iOS: verify registration on device.
FCM acceptance is not device-delivery proof. No payload authorizes navigation.
Android continues to receive only its existing refresh data with package restriction.

### Historical initial iOS rollout checklist

This records the initial schema/client cutover, not current activation status. Use the migration ledger and current [release guide](../docs/RELEASE.md); do not replay applied migrations. Current Production is supported through its separate cohort.

1. Review `supabase/manual_migrations/2026111201_native_push_ios_revocation.sql`
   against Dev foundation and roles. Apply on Dev only after approval, before new
   Backend code. Local tests use isolated PostgreSQL schemas; no live DB verified.
2. Confirm RLS enabled, no client-role privileges or publication for the new table.
   Preserve all existing encryption/fingerprint keys and rows. Do not delete
   tombstones or roll back cancellation support while installations rely on it.
3. Deploy reviewed Backend only with separate approval. Existing Dev configuration
   and service-account authority are reused; Production iOS is not enabled.
4. The operator reports the new Firebase Dev registration, matching APNs key and
   `FCA_IOS_DEV_GOOGLE_SERVICE_INFO_BASE64` update completed (2026-11-12).
   These external settings have not been independently inspected or verified
   end-to-end. Validators reject old/mismatched config. Keep the old Firebase
   registration until signed-device end-to-end validation succeeds.
5. Signed build is a manual `ios.yml` dispatch on develop with
   `build_signed_ipa=true` and `FCA_DEV_SIGN_ENABLED=true`. The workflow maps the
   new certificate secrets into legacy `FCA_PROBE_*` variable names intentionally.
   No workflow was triggered by this work. Real certificate/profile matching,
   signing, App Intents discovery and installation remain remote/device checks.
6. On iPhone test all four events, foreground/background, permission denial,
   token rotation, repeated login/logout, offline logout/reconnect/relaunch,
   account switching, expired refresh sessions, and the double-failure retry UI.
   Ensure no secrets appear in diagnostics. Run Android Dev regression separately.

## Personal billing notifications

Apply the [notification migration](../supabase/manual_migrations/2026121803_billing_notifications.sql)
once after lifecycle and native reminders with the verified billing environment.
Keep both [activation controls](../docs/ENVIRONMENTS.md) off until release review.
Verify the private worker role, native event constraint, RLS and function ACLs.
Use a fresh isolated fca_notices_synthetic database with the [billing test
opt-in](BILLING_SCHEMA.md) for test_billing_notifications.py.

A database trigger queues requests for the linked payer even outside the
family. Approval, decline, cancellation and expiration target the initiating
manager while authorized. A scheduled reduction targets the manager and
members projected to lose Plus. Send a second notice at 24 hours remaining
only if that boundary is still future. The manager receives a plan notice.

Only the payer receives billing problem, grace and recovery details. Normal
renewal is silent. Verified expiration targets the payer and, for family
plans, the current manager. A current-period refund or revocation targets the
payer. In either loss case, notify other affected members only of their own
lost benefit. Deduplicate overlapping roles. Recheck alternate grants before
dispatch and authenticated refresh. The adapter must update the ledger with
verified, ordered state, including explicit expiration and current receipt
termination. A clock-only loss of access does not trigger a database write.
Future authenticated Billing screens must read subscriptions, operations,
periods and effective grants directly, even when no push was delivered.

An updated selection retargets pending notices. Each notice has at most five
minutes from its due time. Only active installations at enqueue are included.
Existing leases, retry limits and uncertain-transport rules apply. Queue writes
roll back with the transaction. Network delivery follows commit and cannot
undo billing. A notification already dispatched cannot be recalled.

With the gate enabled, installation ownership can survive departure. Vehicle
reads still require family access. Android account_refresh prompts authenticated
GET /api/native-push/installations/{installation_ref}/account-events with
expected_generation. It returns up to 20 current personal references, kinds and
time bounds after rechecking ownership and eligibility. Older clients may
ignore the hint. iOS uses a generic alert with the existing installation binding.
Neither payload authorizes a change. Opening any protected view and submitting
any action require fresh server authorization. No billing action links are issued.
