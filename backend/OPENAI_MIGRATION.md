# OpenAI adapter and accounting contract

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

## Configuration and schema

See [ENVIRONMENTS](../docs/ENVIRONMENTS.md) for required names and the [migration index](../supabase/manual_migrations/README.md) for schema dependencies. Live policies are operator-managed; no budget values are published here. Verify the applied schema before deployment and never rerun an already-applied migration.

## Adapter and frozen contract

`ai_service.py` uses official `openai==3.63.0`, Responses, `gpt-6.1-sol`, low,
Standard (`default`), output 2048, timeout 30 seconds, retries zero, strict false,
store false, required tools and no parallel tool calls. Incomplete/refused/multiple
or malformed function responses never dispatch. No fallback or repair calls.
The authoritative runtime continues Pydantic validation and business execution.
There is no model call for approval, cancellation or deterministic execution.

The adapter/contract tests validate the current instruction and tool declarations directly; obtain any diagnostic hashes from the reviewed revision rather than a duplicated document value.

## Cache and pricing

Explicit cache boundary ends at the stable developer instructions (preceded by
tools in provider rendering). Dynamic context/history is after that boundary.
The cache key contains only environment and contract hash. No warming requests.
TTL 30m is a **minimum**, not a guaranteed deletion deadline. `store=false` is not
Zero Data Retention. Live cache behavior remains unverified until separately
approved Development integration.

Amounts use integer nano-USD. Each reservation saves its pricing version and
rates. Requests are bounded at 32,000 compact UTF-8 serialized bytes (`ai_request_encoding.py`). The conservative input
allowance is bytes plus 4096 framing tokens; reservation doubles the worst input
write and full output cost. This is a conservative operational bound, not a
provider-issued tokenizer/invoice guarantee. Unexpected excess is recorded in
full and disables the environment policy. Revalidate the bound on SDK/contract
updates.

Usage must include consistent input/output/total, reasoning, cache reads and
writes. Unrecognized write retention or incomplete usage leaves the whole
reservation open. Usage-derived cost is explicitly not a provider invoice.

## Atomic accounting and retention

`ai_budget_policies` supplies mutable environment-specific limits, with no
business-code budget defaults. `ai_budget_periods` holds settled monthly totals;
`ai_provider_calls` holds individual reservations and usage. Identity fencing,
budget admission and permit acquisition share the existing transaction. The budget admission transaction finishes before provider HTTP. Separately, the
[AI consent dispatch guard](AI_CONSENT.md) intentionally holds a shared consent lock
in a dedicated transaction through the bounded provider call, so acknowledged
revocation excludes later dispatches across workers.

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
loop, and uses separate short DB timeouts there. Independent maintenance runs at
startup and approximately 300 seconds after a committed, non-full batch. A full
batch in any cleanup operation, or a failure, stays due on the next normal
five-second maintenance pass. Deadlines use process-local monotonic time and
reset at restart; no transaction is held while waiting. Concurrent workers retain
the existing SQL/transaction semantics. Admission-time cleanup, quota enforcement,
reservations and settlement are unchanged. No new worker service is added.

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

## Verification

Offline adapter tests assert serialization, request parameters, usage validation and no implicit retries. PostgreSQL accounting/consent tests require isolated local fixtures; see [DEVELOPMENT](../docs/DEVELOPMENT.md). These checks do not establish provider billing, cache behavior or live policy values.
