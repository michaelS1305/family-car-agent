# Billing storage contract

[Migration](../supabase/manual_migrations/2026121801_billing.sql) ·
[Preflight](../supabase/manual_migrations/2026121801_billing_preflight.sql) ·
[Postflight](../supabase/manual_migrations/2026121801_billing_postflight.sql) ·
[Isolated tests](tests/test_billing_schema.py)

This is a storage foundation. There is no checkout, public billing endpoint, provider
receiver, commercial activation or quota change in this migration. The existing
applications and both standalone probes do not write these tables.

## Deployment boundary

For a separately authorized deployment, verify the target against the operator
record and check backups and restore readiness first. Use PostgreSQL 15+ and one
session with an explicit `SET fca.billing_environment = 'development'` or the
separately approved production equivalent before the preflight, migration and
postflight. The setting is session-local. With a transaction pool, independent
submissions can land on different connections. Use a dedicated session or repeat
the explicit setting in the same submission as each script. Do not leave a
setting on a pooled connection. The setting is an operator assertion, not proof
of the database's identity. Missing or invalid settings abort the migration.

Run the read-only preflight and require all results true. Verify table ownership,
DDL rights, normal role membership, and the existing chat ads migration. Apply
once in a maintenance window. ALTER TABLE requires locks on both advertising
tables. The transaction includes the complete DDL and bounded waits. A failure
requires rollback, inspection and a new preflight. If the commit outcome is
uncertain inspect the objects and execution record before considering any retry.
Run read-only postflight immediately, before traffic writes billing data. All
results should be true. The zero-epoch checks can scan existing request history.
Check application health and existing ad policies separately. Keep evidence
outside the repository. Do not replay historical migrations.

A single disabled policy row pins one deployment pair. Development accepts
sandbox and production accepts production. No production sandbox exception is
provisioned. Identifiers use UUIDs, existing user and family keys use integers,
and timestamps use timestamptz. The server must derive deployment and store
from authenticated context and verified provider data. Environment is not a
request parameter. Records lacking verified scope cannot enter the scoped ledger.
Review and quarantine of ambiguous notifications belongs to the future adapter.

## Relationships and writers

| Table | Key and responsibility |
| --- | --- |
| billing_plus_limits | Singleton deployment pair and optional positive daily and monthly limits. Disabled with null limits initially. |
| billing_accounts | One UUID per linked user per deployment and a separate unique provider UUID. Created on demand. Deletion detaches the link. |
| billing_products | Store SKU and base plan unique even for a null Apple plan. Monthly capacity is fixed by plan. Provisioning and activation are privileged operations. |
| billing_subscriptions | One record per store chain. Provider reference and chain uniqueness are store scoped. Account, product, scheduled product and store must agree. Reconciliation deadline, lease and version support optimistic concurrency. |
| billing_operations | Unique key per payer and deployment, SHA-256 sized request fingerprint. Unique open purchase/change per payer and per family. Approval deadlines use the earlier of 24 hours and effective time. |
| billing_selections | Distinct requested members and positions scoped to an operation. Selection alone grants nothing. |
| billing_events | Unique provider event within one deployment/project. Store, source and payer must agree. Only allowlisted flat facts and a fingerprint, never raw bodies. |
| billing_deliveries | One first delivery per event and one row per envelope fingerprint. Increment the count on identical redelivery. |
| billing_transactions | Store transaction and optional provider transaction unique in scope. Prior transaction and linked event belong to the same chain. |
| billing_periods | Unique period number and opening transaction. At most one open allocation period. Intervals are half open. Parent writes serialize overlap checks. |
| billing_seats | Unique seat number, member and allocation order per period. A vacant seat has no row. A deleted member leaves a reserved slot without an identity. |

All eleven tables have RLS enabled with no client policy. The trusted backend
role must bypass RLS, have access to existing user/family rows for membership
locks and use the explicit grants. It has read-only catalog and policy access,
no DELETE or TRUNCATE and column-scoped update permissions elsewhere. Existing
owner-driven cascades still work. Future retention and support actions require
an authorized, audited procedure. Never expose service credentials to clients.
A database owner bypasses role grants. Re-check the actual runtime role before
deployment and use least privilege.

## Invariants for later services

- Resolve live identity and deletion fences before business writes. Verify
  manager, payer, account and membership again at fulfillment. A pending action
  never authorizes a different family. Manager changes invalidate unfinished
  requests. Reconcile completed store actions independently.
- Take existing identity and family locks in their established order. Lock
  affected users deterministically, then payer, subscription, period and seats.
  Lock parent rows before updating children. Use short transactions. Retry
  serialization conflicts after rereading state. Never repeat a purchase or
  hold locks across network calls.
- A verified entitlement requires a bound source, current time bounds and
  membership where applicable. Recheck membership at read time even when the
  seat still says assigned. Carry allocation order forward on renewal. A change
  to a larger product increases capacity in the same period. Close the old
  period before a downgrade. Duplicate family charges are recorded in review,
  not as a second active bound source.
- Validate signed provider provenance, raw body, time and projected facts
  before insert. Reject personal data even in allowed string fields. Validate
  fingerprints on conflicts, implement lease fencing and never infer ownership
  from aliases. Resolve external purchase-chain changes in the adapter.
- Both ad tables receive a nonnegative epoch defaulting to zero. Old explicit
  column writers remain valid. Four billing triggers fence opportunities when
  ad policy is active. State also tracks the last synchronized cycle generation,
  boundary time and finite uncertainty deadline. See [ad integration](CHAT_ADS.md).
  Preserve request idempotency, usage windows and optional ad savepoints.

## Internal ledger

[Ledger](billing_ledger.py) and [integration tests](tests/test_billing_ledger.py).
Use a short caller-owned READ COMMITTED transaction. Start it before constructing
a command, let conflicts escape and roll back, and make no external calls inside.
An authenticated account lookup takes the deletion gate before locking the
matching user and account. Only explicit creation generates a provider UUID.
Both clients must use that same server-issued identity. Never expose internal
source keys or accept a client claim as a verified purchase.

For provider work lock the account before one subscription. Never acquire
identity or family locks afterwards. A detached payer can receive evidence
only on an existing chain. Normalize replacement chains and verify the provider
identity upstream. Record verified transactions separately from a current
snapshot. An absent predecessor can be omitted when no reliable link exists.
Do not infer a link from arrival order. Use stable immutable identifiers.
The subscription version covers transaction changes as well as state updates.
A snapshot requires authoritative verification time and expected version.
Tie conflicts require reconciliation. Terminal transaction changes must be
paired with the corresponding verified state in the same transaction before
serving entitlements. No binding, entitlement grant or webhook is wired here.

After lost commit acknowledgement, discard the connection. Read identity
without creation, recover_purchase, history or state on a fresh connection.
Compare the full intended effect including any terminal status. Absence or
newer state requires reconciliation and never licenses another store charge.
Treat the ledger and its objects as private. Do not log their contents.

For distribution-signed sandbox testing, design an isolated test deployment,
routing and identity checks before device testing. Never admit sandbox evidence
into production or infer the purchase environment from signing alone.

## Effective access

[resolve](billing_entitlements.py) runs inside an existing short READ COMMITTED
transaction before downstream locks. Pass a verified FCA principal and server
deployment. One shared identity lock precedes a fresh statement checking Auth,
deletion and membership alongside all sources. Errors must propagate. Never
reuse the decision across transactions or treat it as permission to mutate a
seat. Recheck under the relevant locks for writes. A concurrent commit after
the statement snapshot is visible on the next decision.

Only bound, verified sources backed by matching verified transactions count.
Renewal intent and sales switches do not cancel paid access. The latest valid
end across sources is informational. Individual grants can expire sooner.
Family seats require an open current period, assignment and current membership.
The allocator must cover verified grace with a valid period and restore seats
on rejoin. Neither manager nor payer receives an implicit seat. Detached payers
can still fund existing families. A trusted, identity-scoped, expiring uncertainty
signal can suppress ads but never extends a grant. Pending alone grants nothing.
The resolver computes eligibility only. Feature activation, configured quota
values and ad policy remain downstream. Never serialize internal grants directly.

Use a fresh fca_entitlement_synthetic database on the isolated cluster below
with test_billing_entitlements.py for the resolver suite.

## Family allocation commands

[FamilyBilling](billing_family.py) operates on a supplied Ledger and connection.
Use one command in a short READ COMMITTED transaction. Take the authenticated
actor's deletion fence before the existing family advisory lock, then lock
the account, subscription and affected rows. Call before other billing locks.
Never perform network work in these transactions. Resolve eligibility on a
fresh statement. Do not reuse a decision to authorize a mutation.

- Start from a verified ledger receipt, the original durable purchase operation
  and a current manager who owns the payment identity. An unattached payment
  without a valid match requires review. Do not change its intended family.
- A manager can append seats in an open period or select members for renewal.
  Supply a stable UUID per command and the observed subscription version.
  Keep deleted and departed slots occupied through the period. Lifecycle
  triggers reconcile membership in the same transaction. The resolver
  independently checks membership. FamilyBilling.sync can also reconcile
  returns during a suspension once verified access resumes.
- A plan request records its source version. Check the payer again before
  handing off to the store. Commit the pending state before contacting the
  store. A lost acknowledgement requires reconciliation. Never redispatch
  based solely on a client retry. Revalidate unexecuted changes on manager
  replacement. Reconcile pending store work from verified evidence.
- Supply the exact verified transaction and normalized snapshot for a new
  period or upgrade. Persist evidence first. Use the family transition command
  for bound family sources. An upgrade grows the current period. Renewal closes
  it and creates a new one atomically. Carry current members by original order
  unless a valid explicit selection applies. Discard superseded schedule choices.
  Grace covers the verified interval. A verified personal transition closes
  family access at the paid boundary. Never rebind an orphaned source.
- A conflicting source, unsupported transition, stale state or unmapped store
  outcome must be reconciled by the future adapter. This module does not
  initiate purchases. Optional [personal notifications](NATIVE_PUSH.md#personal-billing-notifications)
  are enqueued transactionally by the notification migration. A payer decline
  records a cancellation with reason `payer_declined`.

[Family lifecycle tests](tests/test_billing_family.py) use a fresh
fca_family_synthetic database under the same isolation and opt-in rules.
They exercise elapsed database time, separate connections and observed waits.
Store evidence and pre-purchase intent are synthetic. Membership hooks and
provider dispatch are not connected to product routes.

## Cross-component verification

[Journey tests](tests/test_billing_journeys.py) use the migrated database and
real ledger and resolver. Create a fresh fca_journey_synthetic alongside the
other disposable databases. Run test_billing_journeys.py with the same opt-in.
The fixture supplies the authorized binding and allocation rows. It does not
prove approval, provider verification or client behavior.

| Requirement | Evidence | Still required at integration |
|---|---|---|
| One benefit across stores | Two-store refund, revocation, late transaction journey and [personal quota integration](tests/test_billing_quota.py) | Real provider ordering and commercial policy verification |
| No transfer | Concurrent chain claims, payer checks on restore and personal changes | Session binding, store aliases and reconciliation |
| Valid intervals and evidence | Exact end, wrong receipt expiry, absent receipt and expired grant | Timed provider uncertainty and renewal recovery |
| Family continuity | Last-slot blocking, concurrent payer deletion, personal transition, renewal, rejoin and grace | Live membership hooks and normalized provider changes |
| Access controls | Client writes blocked, RLS with temporary read grant rolled back | Verify actual deployment role and privileges |
| Commit recovery | Terminated session before commit and simulated acknowledgement loss | Real network loss during commit |

A current personal lookup filters by eligible or pending states before joining
history. Check the partial index with representative cardinalities when changing
the predicate. Historical family periods cannot cap a personal grant. A verified
transaction cannot simultaneously carry a revocation time. Revalidate backing
evidence even on identical snapshot retries.

## RevenueCat V2 evidence boundary

[revenuecat_adapter.py](revenuecat_adapter.py) is an internal read-only client.
No route, background job or commercial feature calls it yet. See the official
[customer resources](https://www.revenuecat.com/docs/api-v2/customer/resources),
[subscription model](https://www.revenuecat.com/docs/api-v2/subscription-data-model)
and [transaction history](https://www.revenuecat.com/docs/api-v2/subscription-transactions).

1. Inside the existing Ledger scope, use a trusted provider UUID from
   Ledger.identity or an already established subscription. The account reader
   loads the existing chain and one transaction anchor per source. Build the
   client with RevenueCat.from_catalog. The read includes historical products
   even if sales are disabled. Sales authorization remains a separate decision.
2. Release the database connection before awaiting read. Only independently
   verified store evidence may supply a new anchor. Never derive one from an
   alias, transfer, restore, client assertion or the latest store identifier.
   Detached payers can only reconcile existing chains. Replacements with
   independently proven roots remain separate. Ambiguous continuity or a
   changed provider reference needs reconciliation.
3. Treat results as observations. A missing snapshot requires additional
   evidence, including for grace, payment issues, pending changes and adjusted
   ends. Preserve adjusted dates for review. Never infer revocation from a
   shortened period alone. A missing page, conflict or failure invalidates the
   entire read. Pagination is not an atomic provider snapshot.
4. Recheck ownership, identity, lease, version, terminal transactions and
   authorization in a fresh transaction before applying any evidence. Do not
   revoke access from an empty list. No response bodies or credentials belong
   in logs. Keep HTTP debug tracing off.

Only the selected FCA_ENVIRONMENT is used. Under FCA_REVENUECAT_DEVELOPMENT_
or FCA_REVENUECAT_PRODUCTION_ configure PROJECT_ID, V2_SECRET (server-only
customer_information:subscriptions:read) and PRODUCT_IDS (JSON mapping from
local product UUID to project-specific RevenueCat product ID). Keep one
unambiguous base plan per Google SKU. Supply distinct projects and credentials
through deployment configuration only. No credentials are required at startup.

One attempt per page, 100 requested rows, at most 16 pages total across both
endpoints, 512 KiB per page and 12 seconds per read. No redirect or automatic
retry. Defer rate limits to the caller. Oversized histories need explicit
review, never truncation. Use test_revenuecat_adapter with synthetic HTTP
and test_billing_ledger with a disposable PostgreSQL fixture.

## RevenueCat webhook receipt

[POST /api/billing/revenuecat/webhook](revenuecat_webhook.py) is registered
only with the explicit [deployment opt-in](../docs/ENVIRONMENTS.md#backend-runtime).
Verify Authorization and the V1 [signature](https://www.revenuecat.com/docs/integrations/webhooks)
over timestamp, dot and original body bytes before parsing JSON. Limit requests
to 256 KiB and five seconds of body reading, with a five-minute signing-time
window and a fixed-window admission limit of 60 requests per process per second.
These limits do not cover proxy header time or provide distributed rate limiting.
Keep request bodies, credentials and query strings out of access tracing.

One integration per deployment, with a dedicated key and store-specific app
allowlist. V1 does not guarantee a project field. Check it when present and
require the explicit store, app and environment to agree. Reject incomplete
scope (including a temporary grant missing its environment) without storage.
Never infer scope from the URL or an app alone. Recheck this decision before
enabling live delivery. TEST is terminal with empty facts. Unrecognized or
unattributable events with a valid scope enter review. A provider identity in
facts is a candidate only. No automatic ownership or entitlement change occurs.

At READ COMMITTED, a first insert creates an event and its first delivery
together. On conflict a fresh statement sees the committed winner. Identical
signed envelopes increment a counter, new signed envelopes add deliveries.
Contradictory facts are recorded as conflicts (409), without replacing the
original. Pending, retry or leased work moves to review and loses its lease.
Already processed work is not undone. Check conflicting deliveries and lease
ownership before downstream effects. No successful acknowledgement precedes
commit. A storage failure or lost reply requires safe redelivery.

Use test_billing_webhook with a fresh fca_webhooks_synthetic database and
the same isolation as the other Billing tests. Never use real credentials.
Disabling the route requires a restart and does not delete stored receipts.

## Event processing and reconciliation

[Billing processing](billing_processing.py) runs only with the separate
[processing flag](../docs/ENVIRONMENTS.md#backend-runtime). Committed deliveries
signal the next existing recovery tick. Its receipt sweep also recovers missed
signals and abandoned leases on idle servers. A pass handles at most one due
source and four events, with at most one pass running per process.

1. Claim due work with a 30-second lease and SKIP LOCKED. Capture account,
   intent and source versions. Release the database connection.
2. Use verified local receipts for matching duplicates, bounded signed grace
   and natural expiry. A scoped temporary grant can only hold ads until the
   earlier of its end or 24 hours after the original event. It cannot raise quotas.
3. Otherwise obtain complete V2 evidence. Fetch transaction pages only for the
   pinned subscription when known. Discovery requires unambiguous matching
   across the customer's returned chains. An initial binding requires one
   trusted pending purchase. When `provider_reference` is empty, a signed
   INITIAL_PURCHASE or the recovery check below can nominate the first
   transaction. Match complete V2 history, product, identity and time against the locked
   intent before storing the reference. Never accept a client assertion, alias or transfer as
   that proof. Unproven replacements and ownership conflicts require review.
4. Recheck the lease, identity, ownership, versions, receipts and dates under
   locks. Apply the Ledger and family transitions, including trigger-driven
   notification and ad changes, and finish the lease in the same transaction.
   Delivery order does not set entitlement priority. A processed event with
   conflicting redelivery retains its evidence and schedules its linked source.
5. Recheck at paid or grace expiry. A locally observed expiry also schedules
   a check for a missing renewal. Event retries start at five seconds with
   exponential delay capped at 15 minutes, respecting longer Retry-After.
   After eight failed attempts route the event to review. Scheduled source
   checks defer transient failures five minutes and unresolved evidence one
   hour. Review conflicts before any manual correction. Never log payloads.

### Recovery of store operations

When no source is due, the existing scheduled pass can claim one unbound
purchase after five minutes of inactivity. The operation version and update
time fence the claim. Release the connection before reading V2. Require
one unbound chain in the intended store, matching current and historical
payer, original start at or after preparation, unique first transaction,
matching initial and current product and no known anchor collision.
Revalidate under locks within 30 seconds. Never synthesize a webhook.

Five minutes is the minimum interval between discovery claims. The version
ceiling allows at most eight reads and other revisions can reduce that count.
A missing receipt at exhaustion or a rate limit beyond the interval parks
the purchase for review. A later signed initial event can resolve missing
evidence with V2. An unconfirmed plan change after the grace for store
handoff, a conflicting restore or ambiguous ownership requires review.

Restrict review to authorized support using existing records. Verify the
requester and environment, compare operation ID, revision, store, account,
source and verified evidence. Record a minimal audit reference. Do not
disclose other members, credentials or raw receipts. Escalate conflicting
evidence without changing ownership or benefits. No new administrative
endpoint or automatic release of unresolved checkout is provided.

Run the processing and recovery cases via test_billing_notifications with the isolated
notices database. They exercise real PostgreSQL and simulated V2 transport.
The restart case requires loopback at 127.0.0.1, the disposable
`fca_notices_synthetic` database and permission to spawn two local Python
processes. It waits for the actual 30-second event lease. The HTTP test
server stays up while the processing interpreter exits during the simulated
provider read. A fresh processor must respect the active lease, reclaim
after expiry and commit exactly once despite redelivery and closed sales.
The separate commit-loss case interrupts the final database reply after
successful purchase discovery. Neither case verifies a hosted failover.

## Verification and rollback

Use a fresh network-isolated PostgreSQL 17 cluster with a disposable local owner
and empty database as defined by the fixed test DSN. Run from backend with
`FCA_BILLING_SYNTHETIC=1 python -m unittest discover -s tests -p test_billing_schema.py`.
The fixture creates synthetic roles, prerequisite tables and the actual ad schema.
It checks missing scope, late failure rollback, both verification scripts, legacy
Free behavior, grants and concurrency. It needs a new disposable database on each
run. For ledger tests also create an empty fca_ledger_synthetic on the same
isolated cluster and use test_billing_ledger.py as the discovery pattern.
Never use shared or remote databases.

Before activation, return to the previous compatible backend and leave additive
objects disabled. Do not drop evidence. After activation a rollback must preserve
processing of existing purchases, renewals and entitlements even when new sales
are stopped.

## Membership and deletion

The [lifecycle migration](../supabase/manual_migrations/2026121802_billing_lifecycle.sql)
requires the verified billing storage migration, its advertising guards and
the same explicit session environment. Check the deployment ledger first.
Apply once before provisioning any live sources. It verifies six enabled
triggers before commit. Keep lifecycle enforcement installed even if sales
stop. No runtime rollout flag, remote access or scheduled work is needed.

Statement triggers take the existing family transaction lock before membership,
manager or deletion row locks. Authenticated writers must acquire identity
fences first and retain existing application authorization and cleanup rules.
Triggers are invoker-rights integrity checks, never permission to change a family.
New member inserts cannot inherit seats. Changes to users.family_id reconcile
only existing seats. Movement leaves the payer and source binding intact.
Changing family_role is not a transfer of management. A change to
families.created_by_user_id cancels unexecuted requests from the former manager.
Store-pending and verifying operations remain evidence for reconciliation.
Versions fence stale writes. A dropped family closes periods and permanently
orphans sources through the existing binding guard.

[Deletion](../ACCOUNT_DELETION.md) continues through the original transaction.
No account can reclaim a detached billing identity by joining again. Account,
seat, allocator, initiator and selection references detach via foreign keys.
Keep pseudonymous evidence subject to an approved retention policy. Provider
cleanup, identity continuity and erasure still require separate validation.

[Lifecycle tests](tests/test_billing_lifecycle.py) require a fresh isolated
fca_lifecycle_synthetic database and the billing test opt-in. They exercise
real join and account cleanup. Standalone departure, removal, re-entry, moves
and manual management transfer have no public mutation endpoints here.
Their tests exercise the underlying database transitions only.

## Combined verification and rollback

Apply storage, lifecycle and [notification guards](NATIVE_PUSH.md#personal-billing-notifications)
in order. Check the storage preflight before installation and postflight
afterward, including the partial verified-period lookup index. DDL can require
exclusive locks on existing tables. Stop on a failed prerequisite, roll back
the failed transaction and inspect installed objects before resuming.
Never replay a completed migration. Rehearse with representative row counts.

Before paid activation, verify the previous backend with the expanded schema
and all integration flags disabled. After activation, stop new sales separately.
Keep existing rights, ad suppression, deletion and reconciliation operational.
An older binary unaware of paid access is unsafe as a commercial rollback.

Run [proposal decisions](tests/plus_proposal_checks.py) with the same local
Agent PostgreSQL opt-in in a separate process against a fresh disposable
Agent database. The test uses a synthetic binding and verifies both actions
through the decision handler with the real reservation counter.
