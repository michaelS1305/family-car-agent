# OpenAI migration — local implementation checkpoints

No deployment, live database migration or provider calls are authorized by this document.

## Backend environment identity

`FCA_ENVIRONMENT` is required at inference admission. The only canonical values
are `development` and `production`; no default, trimming, alias, URL inference,
project inference or branch inference is permitted. `environment.resolve_environment`
is the single resolver. Missing/unknown/conflicting values produce a sanitized
`ai_environment` diagnostic and block inference.

Existing optional `NATIVE_PUSH_ENVIRONMENT` and `APPLE_CREDENTIAL_ENVIRONMENT`
remain `dev`/`prod`. If present they must match the explicit mapping from the
central identity. Empty configured component values are rejected. Their existing
credential, package and Supabase checks remain untouched. The AI resolver does
not load credentials or replace those checks, and is not a startup gate.

Proposal approval, rejection, deterministic execution and recovery of already
persisted proposals do not require inference and must remain available even when
central identity is invalid. Normal app functions remain unchanged.

## Owner deployment checklist (future approval required)

* Set `FCA_ENVIRONMENT=development` on Development Backend and its applicable
  workers. Verify agreement with existing configured Push/Apple identities.
* Production will require explicit `FCA_ENVIRONMENT=production` during its own
  separately approved deployment. Do not configure or deploy Production now.
* Configure the approved Development policy through DB: USD 3 monthly, 200 logical
  inference messages daily, 3000 monthly; reset boundaries UTC.
* Production policy must remain disabled/unconfigured: its monetary budget and
  proposed quotas have not been approved for activation.
* Add the separate environment-specific OpenAI key securely only when deployment
  is approved. Never store it in this repository or logs.
* Coordinate migration with draining and replacement of all old Backend and
  deletion workers; old SQL table names cannot run after the rename.

## Adapter and frozen contract

`ai_service.py` uses official `openai==3.63.0`, Responses, `gpt-6.1-sol`, low,
Standard (`default`), output 2048, timeout 30 seconds, retries zero, strict false,
store false, required tools and no parallel tool calls. Incomplete/refused/multiple
or malformed function responses never dispatch. No fallback or repair calls.
The authoritative runtime continues Pydantic validation and business execution.
There is no model call for approval, cancellation or deterministic execution.

The existing prompt SHA-256 is
`ab82ec9435eb9f540e01e730821c83a6a8b63ff20063c9242d65df3b982f21a4`.
Canonical declarations SHA-256 is
`553ef71d72c04e83bd68ed48a5aa0f31d7a62f16bd6a746895e4fb04d02964a3`.
The offline SDK test checks every nested schema against those declarations.

## Cache and pricing

Explicit cache boundary ends at the stable developer instructions (preceded by
tools in provider rendering). Dynamic context/history is after that boundary.
The cache key contains only environment and contract hash. No warming requests.
TTL 30m is a **minimum**, not a guaranteed deletion deadline. `store=false` is not
Zero Data Retention. Live cache behavior remains unverified until separately
approved Development integration.

Standard USD/million as checked 2026-12-03: input 2, read 0.10, 30m write 2.50,
output 10. Reasoning is included in output, not added twice. Sources:
https://developers.openai.com/api/docs/models/gpt-6.1-sol
https://developers.openai.com/api/docs/guides/prompt-caching

Amounts use integer nano-USD. Each reservation saves its pricing version and
rates. Requests are bounded at 24,000 serialized bytes. The conservative input
allowance is bytes plus 4096 framing tokens; reservation doubles the worst input
write and full output cost. This is a conservative operational bound, not a
provider-issued tokenizer/invoice guarantee. Unexpected excess is recorded in
full and disables the environment policy. Revalidate the bound on SDK/contract
updates. Maximum reservation under these bounds is USD 0.18144 per call.

Usage must include consistent input/output/total, reasoning, cache reads and
writes. Unrecognized write retention or incomplete usage leaves the whole
reservation open. Usage-derived cost is explicitly not a provider invoice.

## Atomic accounting and retention

`ai_budget_policies` supplies mutable environment-specific limits, with no
business-code budget defaults. `ai_budget_periods` holds settled monthly totals;
`ai_provider_calls` holds individual reservations and usage. Identity fencing,
budget admission and permit acquisition share the existing transaction. No DB
connection remains open across the provider HTTP call.

Quota counts distinct logical inference requests only. Additional attempts use
new monetary reservations but preserve the original quota dates. Requests
cancelled with proof of no dispatch do not consume message quota. Unknown costs
are never automatically released when a permit expires or an account is deleted.
Open obligations from previous months continue reducing available funds.

After a quota window ends and the chat is terminal, account/request/attempt links
are cleared. Confirmed account deletion clears FK references immediately; monetary
history and outstanding amounts remain. Terminal financial rows expire after 12
months; unresolved obligations are retained. Cleanup is bounded to 100 rows per
operation, runs during admission and independently in the existing maintenance
loop, and uses separate short DB timeouts there. No new worker service is added.

Initial policy SQL for owner review, **not executed on live DB**:

```sql
BEGIN;
INSERT INTO public.ai_budget_policies
  (environment,enabled,monthly_budget_nano,daily_messages,monthly_messages)
VALUES ('development',false,3000000000,200,3000);
COMMIT;
```

This is deployment configuration, not a business-logic default. It intentionally
does not overwrite an existing policy or activate inference. The owner may enable
that policy after schema/configuration checks and separate integration approval.
Do not create or enable a Production policy with guessed values.

## Cutover and rollback

The exact new migration is `2026120301_ai_provider_budget.sql`. It renames the two
capacity tables and pool, preserves permits, and creates the three accounting
tables. Old SQL workers must not run after the rename. Deploy mobile compatibility
for both capacity error codes before retiring the old Backend error code.

During rollback disable new inference through DB policy first; keep proposal
decisions available. Do not erase or refund ledger rows. Do not automatically
fall back to Gemini. Restoring old Backend binaries requires a coordinated schema
rollback after draining; financial tables/history must remain preserved.

`SMART_AGENT_ENABLED` remains unchanged and defaults false. It is not the budget
switch because it also gates structured decisions. Missing identity/policy or
disabled policy is an inference-only block.

## Logs and verification boundaries

Lifecycle events carry version, fixed stage/outcome, optional UUID correlation,
allowlisted function/reason and bounded numeric metadata. No arguments, personal
values, raw exceptions or conversation text are emitted. Context/proposal events
inside transactions are staging observations; finalization is logged after commit.
Provider status/latency and usage estimates remain distinct from business outcome.
No Monitor dashboard, external exporter or alert platform is implemented.

Historical research adapters/fixtures remain historical. The old paid evaluator's
runtime entry point is retired explicitly; it cannot accidentally run against the
new adapter. Frozen research evidence and financial evaluation ledgers are untouched.
Legacy local test DSN names are temporarily accepted alongside `AI_TEST_DATABASE_URL`;
all retain explicit disposable-local-host guards. Production dependencies no longer
include google-genai. Other Google integrations are unchanged.

Direct provider, true cache-hit, Apple-platform and physical-device acceptance must
be reported separately from mocked transport, Linux Swift and synthetic PostgreSQL
tests. No live integration, deployment or migration is authorized by local success.

## Executed local verification (2026-12-03)

- Backend discovery: 1,386 discovered; 823 passed, 563 skipped, zero failures/errors.
  Database/opt-in suites are not counted as passed by this run.
- Separate real PostgreSQL 17.11: 15 exact migration/budget tests, 43 agent
  transaction tests, 27 deletion regression tests and 18 capacity tests passed
  (the capacity suite includes six real PostgreSQL tests).
- Swift Chat checks: 81 passed on Linux; Android devDebug ChatState: 10 passed
  offline. These are not signed builds or physical-device acceptance.
- Workflow policy: 22 passed; component classifier: 18 passed in WSL.
- Official SDK request/response tests use blocked/mock transport; no provider call.
- Existing proposal approval was tested with absent central identity and disabled
  budget policy and remained available, without creating a provider ledger entry.
- Git diff whitespace check passed. No commits, remote changes or live migrations.

The broad database regression suites not included in the targeted runs remain
unexecuted in this verification cycle. Direct OpenAI authentication, actual cache
hits, invoice reconciliation and full Xcode/device validation need separate approval.
