# Smart agent implementation guide

This is the current contract overview, replacing accumulated implementation-session reports. Historical development remains in Git; old provider experiments and local test totals are not current operating instructions.

## Active path

The chat API coordinates durable requests and identity through `chat_service.py`; inference admission/accounting lives in `ai_capacity.py`, with provider serialization in `ai_request_encoding.py` and the OpenAI adapter in `ai_service.py`. The provider/model contract is documented in [OPENAI_MIGRATION](OPENAI_MIGRATION.md). The older semantic-resolution design is [historical](AGENT_SEMANTIC_RESOLUTION.md).

The model proposes structured operations; Pydantic validation, permissions, target resolution and execution remain server-owned. Model output is not authority to bypass family scope, confirmation, or deterministic business checks. Approval/cancellation of existing proposals does not require a new inference call. Clarifications and valid selection proposals remain successful logical responses; model validation failures are not advertising-eligible.

## Context and selection safety

For user-scoped operations, the first identity lookup selects the lock. After acquiring it, `deletion_gate.require_user` checks the auth account, deletion fence and user mapping in one fresh database snapshot. Claim, capacity admission and finalization start their transaction before the identity check. Keep the nested savepoint for optional ad stamping so a stamp failure cannot roll back a valid answer.

`AgentTools` reads the request and context together by request, user and family. After the lease and Safe Retry checks, it verifies family scope again and reads both ordered lists in one statement. Each list independently fetches up to 65 rows to detect overflow beyond 64. Dispatch still checks the lease and locks the current context revision before acting. Do not carry authorization across these transactions.

`agent_runtime.py` and the input builders preserve task/selection information needed for follow-up requests. Numeric and named choices must resolve against the same eligible context. Do not silently truncate selection options, IDs or required task state. History is bounded independently of persistent recovery evidence.

The provider request is measured as compact UTF-8 JSON (`ensure_ascii=False`, finite values only) with a 32,000-byte cap shared by admission/reservation logic. This matches the adapter's wire encoding rather than counting escaped Hebrew characters. `AGENT_INPUT_LIMIT` is an explicit pre-provider failure; diagnostics describe sizes/stages, not chat contents. The cap is not a target and does not authorize larger budgets or additional calls.

## Consent, quotas and retries

- [AI_CONSENT](AI_CONSENT.md): account consent is enforced before new work/reservation and at the provider boundary; revocation is synchronized across workers.
- [CHAT_HISTORY_RECOVERY](CHAT_HISTORY_RECOVERY.md): one-hour recovery, durable evidence and separate content retention.
- [CHAT_SAFE_RETRY](CHAT_SAFE_RETRY.md): proven pre-provider/pre-dispatch failure only, original identity/fingerprint/context, atomic attempt limit. No retroactive eligibility.
- [AI_QUOTA_PRESENTATION](AI_QUOTA_PRESENTATION.md): server-derived remaining percentages; clients do not own counters.
- [CHAT_ADS](CHAT_ADS.md): completed eligible logical responses only; no extra provider call and no ad content in history/context.

Retry uses existing quota identity and budget safeguards. Unknown provider outcomes retain conservative financial obligations. Never infer safe execution from HTTP status or response wording alone. Existing requests and completed responses must not be reset to work around a failure.

## Verification

Use the ordinary Backend suite and focused context, selection, safe-retry, consent, ads and budget suites. Real PostgreSQL concurrency/migrations require guarded disposable local fixtures, not the ordinary mocked suite. [DEVELOPMENT](../docs/DEVELOPMENT.md) distinguishes these levels. Provider calls, live policy changes and physical device acceptance require separate authorization; prior reports do not prove current live behavior.
