# Account-level AI consent

Current contract; source: `ai_consent.py`, `ai_consent_api.py`, `ai_capacity.py`, `chat_service.py` and `ai_service.py`. This is independent of onboarding legal acceptance and advertising/UMP consent.

## Stored decision and API

The dedicated migration is [2026120901_ai_consent.sql](../supabase/manual_migrations/2026120901_ai_consent.sql). It defines `ai_consents` and `ai_consent_events` with account identity and deletion relationships. Missing state means `undecided`, never implicit consent. Current notice version is `openai-1`.

Authenticated `GET /api/chat/ai-consent` returns `state`, `notice_version`, `accepted_version`, `revision`, `updated_at` and `allowed` with `Cache-Control: no-store`. No record returns revision zero and allowed false.

Authenticated `POST /api/chat/ai-consent` accepts only:

```json
{
  "state": "granted",
  "notice_version": "openai-1",
  "expected_revision": 0,
  "operation_id": "00000000-0000-4000-8000-000000000001"
}
```

This is a synthetic request shape, not a command to grant anyone consent. Other decisions are `declined` and `revoked`. The server supplies identity/time. The operation UUID makes an exact replay safe; an old grant replay returns the current snapshot rather than undoing withdrawal. Mismatched operation payload or revision returns 409. Unavailable identity returns 403; operational failures return 503 with `Retry-After: 2`. Clients must not display success before server confirmation.

## Admission and provider boundary

New inference is checked before new request work/rate consumption and again before monetary reservation. `dispatch_guard` rechecks account/consent with database locks across workers immediately around the bounded provider invocation. It holds a transaction and shared consent lock through that invocation. This is a deliberate exception to general short-transaction guidance: do not remove the fence or replace it with a process-local flag.

Revocation takes the conflicting lock and can report success only after the protected invocation releases it. A confirmed revocation prevents a later provider dispatch. An already dispatched request may finish and settle normally; revocation does not erase financial obligations, pending state or attempts. Lock timeout/failure is not a successful revocation.

History reads, copying, outcome lookup and existing non-AI proposal decisions remain separate from new inference. Safe retry that would invoke AI must satisfy current consent as well as existing context/attempt/window checks. Requests blocked before inference do not gain ad eligibility merely by failing the consent check.

## Mobile behavior

Both apps use the same approved Hebrew notice and privacy link. First entry can present the decision; declining does not force the dialog on every subsequent entry. Settings provides a server-backed control to reopen consent management. Revocation is explicit; navigation/dismissal is not consent. Other app capabilities remain available. Preserve identity partitioning and no optimistic success on network failure.

## Verification and rollout

`tests/test_ai_consent.py` covers admission and the real PostgreSQL fence when explicitly enabled; `tests/test_ai_consent_api.py` covers the API boundary. Mobile checks cover notice equality, presentation stability, settings and server-confirmed state. Concurrency tests require the suite's disposable local DB, not Supabase. See [DEVELOPMENT.md](../docs/DEVELOPMENT.md).

Consult the [migration index](../supabase/manual_migrations/README.md) before deployment. Do not replay an already applied migration or grant consent to existing users. Coordinate Backend enforcement and compatible clients; older code that bypasses the provider fence is not a safe rollback. Account deletion removes the consent records through the schema's identity relationships.
