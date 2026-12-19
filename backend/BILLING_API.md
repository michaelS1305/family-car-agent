# Billing API for Android and iOS

[Storage and processing](BILLING_SCHEMA.md) · [Runtime flags](../docs/ENVIRONMENTS.md#backend-runtime) · [HTTP tests](tests/test_billing_api.py)

All paths below are relative to `/api/billing`. Use HTTPS, a single FCA
Authorization bearer credential and JSON. Identity comes from the current
verified session. Never send a payer ID, price, capacity, entitlement,
transaction ID or receipt as authority. Never persist the private response
in an HTTP cache. Dates are ISO 8601 instants with timezone. IDs are UUIDs.
Treat source versions and operation versions independently.

## Reads and SDK identity

| Method and path | Input | Success (200) |
|---|---|---|
| GET /status | none | plus, personal, family (booleans), as_of, valid_until (nullable), sources, operations |
| POST /account | empty | app_user_id, the stable opaque SDK identity for this session owner |
| GET /catalog | store=app_store or play_store | products with id, plan, capacity, sku, base_plan (nullable), period and available |
| GET /family | manager only | period or null. Period has source_id, version, plan, capacity, until, seats and selected |
| GET /operations/{id} | authorized participant | operation |

Use the effective plus flag for presentation. Personal and family indicate
types of active grants. Neither a payer role nor a locally cached SDK response
is an entitlement. Sources describe the payer's bound subscriptions with
id, store, plan, access, renewal, until, grace_until, version,
scheduled_product_id and effective_at. The last three date values other than
as_of may be null. Source state can lag wall-clock expiry. Operations lists
up to 25 recent open or review IDs. Retain the operation ID for a specific flow.

Seats contain number, status and member_ref (null for a reserved place
without a current member). Selected contains ordered current member refs.
Use the existing family directory for display. A payer outside the family
gets only the operation and payer fields. Recheck session and current
authorization after a notification or account switch. Discard stale screen
responses and bind the SDK to the new session before store actions.

## Mutations

Send one fresh UUID in `Idempotency-Key` for each new logical request in
the first table. Retain it across transport retries with the identical body.
Use the product UUID obtained from the requested store. Store-localized price
and current purchase capability must be confirmed by the native store.
The catalog reports server availability, not permission to buy.

| Method and path | JSON fields | Who |
|---|---|---|
| POST /purchases | product_id | payer, also current manager for family |
| POST /restore | store, optional source_id | payer of the source |
| POST /family/seats | source_id, version, members | current manager |
| PUT /family/next-period | source_id, version, members | current manager |
| POST /changes | source_id, version, product_id, members | current manager, also payer for personal upgrade |

Members is an ordered array of distinct public member UUIDs, at most eight,
subject to verified current membership and capacity. Append only to available
seats. For a downgrade choose the retained members when capacity is insufficient.
Supply an empty list for upgrades and conversion to personal. Never replace a
paid seat. Selection does not grant immediate access.

Existing operations use their ID and state as the retry boundary. Return
values are current state, never a fresh instruction to repeat a store charge.

| Method and path | JSON fields | Effect |
|---|---|---|
| POST /changes/{id}/approve | version, optional dispatch=false | payer authorizes, then separately submits dispatch=true with the returned version immediately before store handoff |
| POST /changes/{id}/decline | version | payer declines an awaiting request |
| POST /changes/{id}/cancel | version | initiating current manager cancels before store handoff |
| POST /operations/{id}/sync | empty | payer reports return from store. Signals pending verification without accepting payment data |

All successful mutations return the same operation shape as GET by ID,
except account. Fields are id, kind, status, version, expires_at, product_id,
source_id and store. The date and both resource IDs can be null. Kinds are
purchase, restore, allocate, next_period and change. Never echo provider
identifiers into analytics, push or application logs.

## Store flow and recovery

1. Fetch status and catalog locally. Prepare the SDK account on demand.
   Disable unsupported store transitions. Use an existing source for plan
   changes. Do not open a second subscription to emulate switching.
2. Persist the request key before preparation. Start native checkout only
   for a fresh authorized handoff, once. Changes go through awaiting_payer,
   authorized and store_pending. A cancelled or expired request cannot be
   dispatched. Never retry the native purchase automatically.
3. After the store returns, sync the operation and fetch status. A signed
   initial event can complete before sync. After an interruption, recover
   the operation by ID even when the store UI reported cancellation or timed
   out. Without a webhook, the server can verify an authorized purchase
   against a unique matching V2 history during scheduled recovery. The
   client cannot establish ownership or prove that no payment occurred.
4. For a user-initiated native restore, use the current SDK identity. Submit
   the known same-store source to schedule verification. Without an established
   source expect review_required. Never switch owners based on an alias.
5. While store_pending or verifying, show pending state and preserve the
   last server-confirmed benefits through their verified end. Refresh on
   foreground, explicit user request or notification. Avoid continuous polling.
   completed means the operation finished. Always reread status and family
   before displaying benefits. A scheduled change may take effect later.
   Treat created as pending, cancelled and expired as terminal, and
   review_required or a persistent unresolved handoff as a support case.
   On HTTP 409 REVIEW_REQUIRED, keep the original operation ID and stop
   checkout. A late verified receipt may resolve missing evidence. Never
   promise cancellation, resend payment or clear the operation locally.

## Errors and retries

| HTTP | Handling |
|---|---|
| 400 INVALID_HEADERS or 422 validation | Fix duplicate headers, malformed UUIDs, fields or versions. Do not retry unchanged. |
| 401 | Refresh authentication, verify the same account before resuming. |
| 403 ACCOUNT_UNAVAILABLE, MANAGER_REQUIRED, SALES_DISABLED | Stop the action. Never bypass a deletion or permission gate. |
| 404 NOT_FOUND | Missing or unauthorized resource. Route absent when disabled. |
| 409 STATE_CHANGED, KEY_REUSED, PRODUCT_UNAVAILABLE, ALREADY_COVERED, EXISTING_SOURCE, INVALID_SELECTION, BUSY | Refresh authoritative state and resolve the conflict. Never generate a fresh key to bypass a pending store action. |
| 503 RETRY_SAME_KEY, PROCESSING_DISABLED or lost response | Check the known operation first. Retry a transient failure with bounded backoff and the same key. Wait for processing to be enabled if disabled. |

Use HTTP status first. Domain errors use a detail string. Authentication
and request validation can return structured detail. Never render raw errors.
The signed provider endpoint remains POST /api/billing/revenuecat/webhook.
It is not a mobile endpoint.
