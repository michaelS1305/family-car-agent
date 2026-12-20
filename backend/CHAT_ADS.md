# Chat ads control plane — phase 1

This component never contacts Google, loads creatives, invokes AI, or changes AI
quotas. Both canonical environments are seeded **off**. Mobile integration and
commercial activation require a separate release/approval. No ages, birth dates,
login scopes, or subscription records are introduced.

## Optional billing integration

`FCA_BILLING_ADS_ENABLED=1` requires the verified [billing schema](BILLING_SCHEMA.md).
Default off. Keep this gate consistent across processes. To switch modes, turn
ad serving off with a new policy version first, drain old instances, then use a
fresh policy version and effective time before serving. The gate never enables
serving by itself. Already issued client permits retain their original short TTL.

With integration enabled the [local entitlement query](billing_entitlements.py)
checks the fenced identity in the caller's transaction. Verified personal or
allocated family access, including verified grace, suppresses opportunities.
A non-renewing grant lasts through its verified interval. Multiple grants combine
by existence. Pending alone confers nothing. Only trusted backend code may call
`record_hold` with a scoped finite absolute uncertainty deadline. Repeated
reads never extend it. The future provider adapter must supply that deadline.
An unavailable decision yields no ad permit. No provider request is involved.

Billing writes affecting a current source, receipt, seat or period advance a
per-user generation under the state lock when policy mode is not off. This
conservative invalidation may skip a candidate at a source change. It grants
nothing. Hold extensions also invalidate old opportunities. Generation numbers
are opaque and may advance several times within one transaction. Stamping reads
the generation without locking state, checks both creation and completion,
and excludes chats crossing a boundary. Sync locks state before a fresh decision
and resets only cycle progress on a new generation. Prior stamped work still
counts once toward lifetime totals. Claim requires that same generation and
rechecks membership under a shared user lock before taking the state lock.
With billing integration enabled, an empty sync skips only the final state
update when both generation and policy version are unchanged. Claim still
uses the fresh eligibility decision, including suppression and nonzero epochs.
A change committed first fences the permit. A writer waiting behind a claim
cannot rescind an already committed permit. Membership writers must synchronize
seats in their own transaction.

Run [integration tests](tests/test_billing_ads.py) in a fresh isolated PostgreSQL
17 database named `fca_ads_billing_synthetic` using the billing test opt-in.

## State and consistency

`ad_policies`: environment (`development` / `production`), mode (`off`, `test`,
`commercial`), increasing version, frequency (default 2), permit_seconds (1–300),
effective_at and updated_at (server timestamps).

`ad_user_state`: primary key (environment,user_id), policy_version, lifetime
completed_count, cycle_count. User FK cascades on account deletion.

`chat_requests`: ad_environment, ad_policy_version, ad_counted,
ad_opportunity_id, ad_claimed_at, ad_permit_expires_at. No ad content is stored.
Metadata survives conversation retention; existing account deletion removes the
requests before deleting the user. Never reset these fields during retention.

Only the real AI answer finalization and durable proposal recovery stamp a
candidate, in a nested savepoint of the existing finalization transaction.
Decision, rejection, failure, compatibility replies and content-free recovery
receipts are excluded. A candidate must have started after the current policy's
effective_at, and complete while that version is active. This intentionally
excludes requests already in flight at activation/version change.

Stamping failures roll back only the savepoint, emit a content-free diagnostic,
and skip that candidate permanently. Counter failures roll back only the separate
ads transaction: the durable candidate can be counted on a later synchronization.
No inference/business action is repeated. A missing migration also fails closed
for ads, not for chat. Apply migration first to avoid missed candidates.

After chat commit, synchronization locks identity -> policy SHARE -> user state
-> candidate requests (completed_at,id). Concurrent devices cannot count twice.
Finalization holds no ads state lock; synchronization never holds a chat lease.
Synchronization is also invoked by claim, not by pagination. Old-version pending
candidates contribute to the lifetime count but cannot advance the new cycle.
Version changes reset the cycle. Disabled periods create no candidates and no
backlog. Normal chat processing invokes no additional network call.

Ads connections wait at most 1 second for the pool; optional SQL uses bounded lock
and statement timeouts. The completion stamp restores the caller's timeout
settings. Pool/SQL/identity/environment failures expose only a safe disabled
result; never log exception bodies or payloads.

## HTTP contracts

Both endpoints use existing authenticated-user dependency and `Cache-Control:
no-store`. Authentication errors retain existing HTTP behavior. Invalid UUID,
missing/naive session timestamp, or extra claim fields return HTTP 422. Operational
ads outcomes return HTTP 200; they never consume AI quota.

`GET /api/chat/ads/policy`

Active response:

```json
{
  "status": "enabled", "mode": "test", "ads_allowed": true,
  "version": 2, "frequency": 2, "permit_seconds": 300,
  "effective_at": "2026-12-06T12:00:00+00:00",
  "server_time": "2026-12-06T12:05:00+00:00",
  "personalized": false, "rdp": "regional_consent", "entitlement": "standard"
}
```

An existing off/not-yet-effective/ineligible policy has `status=disabled`,
`mode=off`, `ads_allowed=false` with the remaining policy fields above. A missing
policy returns only `status=disabled, mode=off, ads_allowed=false`. An operational
failure returns `status=unavailable, mode=off, ads_allowed=false`. Consumers must
fail closed on unknown/missing fields. This GET does not issue a display permit.

`POST /api/chat/ads/opportunities/{request_id}/claim`

```json
{"session_started_at": "2026-12-06T12:04:00+00:00"}
```

Use the server-aligned time of the current chat entry. It only narrows eligibility;
it cannot extend the server's opportunity deadline. It is not a security token or
proof of rendering. Mobile must independently restrict claims to newly delivered
answers in its current live session, never historical pagination/re-entry.

Granted response:

```json
{
  "status": "granted", "mode": "test", "version": 2,
  "opportunity_id": "UUID", "anchor_request_id": "UUID",
  "server_time": "2026-12-06T12:05:00+00:00",
  "expires_at": "2026-12-06T12:09:00+00:00",
  "personalized": false, "rdp": "regional_consent"
}
```

Other responses: `{"status":"not_due"}`, `{"status":"already_consumed"}`,
`{"status":"expired"}`, `{"status":"disabled","mode":"off"}`, or the
unavailable result above. Unknown requests/other owners/families do not disclose
existence. Current DB family membership is revalidated before claiming.

Grant is consumed atomically before returning. Lost HTTP response means lost
opportunity: a repeat returns already_consumed, never the original permit. No
client retry. Permit expiry is the earlier of claim time + permit_seconds and
completion time + permit_seconds; at most five minutes from completion. Expired
opportunities never become valid again through timestamp changes.

## Policy operations and limits

Every policy UPDATE must increase version and supply a non-past effective_at.
Use server `clock_timestamp()` plus an adequate scheduling margin, e.g. one second.
There is one policy row, not a schedule/history table: replacing it with a future
effective version disables new claims until that time (the old version does not
remain active). This conservative transition avoids old-cycle leakage.

Switching to off rejects new claims immediately. An already returned permit cannot
be revoked offline: mobile code must remove an ad on a disabled policy,
policy error, consent change, chat exit, or permit expiry. No polling. Client must
discard late callbacks and keep at most one visible ad; a failed replacement keeps
the previous ad only through its original expiry. These UI/SDK responsibilities are implemented separately in
[Android](../android/CHAT_ADS.md) and [iOS](../ios/CHAT_ADS.md).

`ads_allowed(user)` is the sole future entitlement seam; currently it requires a
family context. It does not infer adulthood or implement Plus. Commercial mode
is representable but never seeded or enabled. Teen/privacy configuration must be
verified in mobile and AdMob before any real advertising.

## Initial schema installation procedure

The owner reported this migration applied to both environments. Do not run the procedure below on an existing target; use the [migration index](../supabase/manual_migrations/README.md) and read-only verification. These steps describe a new, uninitialized target only.

1. Verify target identity and an appropriate backup; verify the existing
   `2026120501_chat_history_recovery.sql` migration is already applied. Do not
   rerun it or any earlier migration.
2. Inspect for conflicts: ad_policies/ad_user_state, ad_policy_version_guard,
   and the six ad_* columns must not exist. Check lock availability. The migration
   is intentionally one-time; do not make it idempotent by deleting existing data.
3. Run the exact `2026120601_chat_ads.sql` in one transaction as schema owner.
   Lock timeout is 5s and statement timeout 60s. On error, ROLLBACK and investigate.
4. Verify both policy rows have mode=off, frequency=2, permit_seconds=300; state
   table is empty and historical chat_requests have null ad_environment. Verify
   the constraints, partial indexes, RLS and service-role grants. Verify anon and
   authenticated have no direct access to the new tables or chat metadata.
5. Deploy compatible backend only after separate release approval. Existing
   clients ignore this additive control plane. Leave both policies off.
6. Run authenticated read-only policy checks: ads must remain disabled. Do not
   change quotas (Production is already 10/day and 300/month) or budgets.

Rollback: disable policies with a new version first. Old backend can coexist with
the additive schema while ads remain off. Keep metadata/state; do not delete or
reset counters to roll back code. Commercial activation requires a separate owner
decision after client, consent, store and privacy acceptance.

## Tests

Normal Backend CI: `python -m unittest discover -s tests -v` (no live DB).
`tests/test_chat_ads.py` includes opt-in PostgreSQL tests using only the fixed
synthetic target `fca_ads_synthetic` on loopback PostgreSQL 17. Run those with
`FCA_ADS_SYNTHETIC=1` inside a network-isolated disposable container namespace,
not against an owner-supplied DSN. It requires an empty synthetic public schema.
The test fixture creates roles and synthetic identity/chat tables, then runs the
exact migration. Do not point other test suites at this fixture.
