# Explicit safe retry

Verify `supabase/manual_migrations/2026120701_chat_safe_retry.sql` is already applied before
deploying this Backend; do not rerun it. No existing request is backfilled. Deploy Backend before
mobile clients. Mixed old/new Backend workers must be drained: old workers cannot
enforce the saved context revision of an accepted safe retry. Do not roll back to
old workers while accepted safe retries can still be processed; drain/resolve them
first. The additive column can remain; do not delete its evidence.

Only an `AgentInputLimit` raised before provider/dispatch can create evidence.
The failed transition and evidence write share a transaction and lease fence.
Eligibility also requires no provider record, permit, action or proposal, unchanged
context revision, retained content, fewer than three attempts and an unexpired
original one-hour window. Legacy failures remain ineligible.

## API

`POST /api/chat` adds optional integer `retry_failed_attempt` (1 or 2). It requires
`agent_protocol=agent-proposals-v1` and `recovery_protocol=chat-recovery-v2`.
The request ID, text/fingerprint and original started_at are preserved. The integer
identifies the failed attempt being explicitly retried, not a new logical message.
The existing admission lock and request row lock consume it atomically. Replays
of an accepted command resolve its outcome instead of reopening a later failure.

Error `detail.safe_retry` and failed user history rows' `safe_retry` are optional:

```json
{"attempt":1,"started_at":"2026-12-07T10:00:00+00:00","expires_at":"2026-12-07T11:00:00+00:00"}
```

Absence/null means no server authorization. The server rechecks all conditions on
every explicit retry. `SAFE_RETRY_UNAVAILABLE` is terminal for that command.
Ordinary uncertain recovery is unchanged. No new bubble, quota identity or ad
identity is allocated. Each provider attempt still requires its own reservation.
Metadata contains only enums/counters/context revision, not conversation content.
Existing 7-day display, 30-day content cleanup and one-hour deadline are unchanged.

## Read-only preflight

Save the result for comparison. Require `missing_objects=[]`,
`safe_retry_column_exists=false`, the validated state/attempt constraints and the
enabled fingerprint trigger. Confirm the owner has migration permission. Never
run the migration a second time.

```sql
WITH target AS (SELECT * FROM pg_class WHERE oid=to_regclass('public.chat_requests'))
SELECT jsonb_build_object(
 'database',current_database(), 'role',current_user,
 'server_version',current_setting('server_version'),
 'missing_objects',(SELECT coalesce(jsonb_agg(name),'[]') FROM unnest(ARRAY[
   'public.chat_requests','public.chat_context','public.chat_tool_actions',
   'public.chat_action_proposals','public.ai_provider_calls','public.ai_call_permits'
 ]) AS t(name) WHERE to_regclass(name) IS NULL),
 'safe_retry_column_exists',EXISTS(SELECT 1 FROM information_schema.columns
   WHERE table_schema='public' AND table_name='chat_requests' AND column_name='safe_retry_metadata'),
 'columns',(SELECT jsonb_agg(jsonb_build_object('name',column_name,'type',data_type,'nullable',is_nullable))
   FROM information_schema.columns WHERE table_schema='public' AND table_name='chat_requests'),
 'constraints',(SELECT jsonb_agg(jsonb_build_object('name',conname,'validated',convalidated,'definition',pg_get_constraintdef(oid)))
   FROM pg_constraint WHERE conrelid=to_regclass('public.chat_requests')),
 'triggers',(SELECT jsonb_agg(jsonb_build_object('name',tgname,'enabled',tgenabled,'definition',pg_get_triggerdef(oid)))
   FROM pg_trigger WHERE tgrelid=to_regclass('public.chat_requests') AND NOT tgisinternal),
 'security',(SELECT jsonb_build_object('owner',pg_get_userbyid(relowner),'acl',relacl::text,
   'rls',relrowsecurity,'force_rls',relforcerowsecurity) FROM target),
 'policies',(SELECT coalesce(jsonb_agg(to_jsonb(p)),'[]') FROM pg_policies p
   WHERE schemaname='public' AND tablename='chat_requests')
) AS preflight;
```

## Read-only postflight

Require jsonb/nullable/default-null, a validated new constraint and zero metadata
rows immediately after migration (before deploying the new Backend). Rerun the
preflight query and compare security, policies, original constraints and triggers:
they must remain unchanged. The new column/constraint are the only additions.

```sql
SELECT jsonb_build_object(
 'column',(SELECT jsonb_build_object('type',data_type,'nullable',is_nullable,'default',column_default)
   FROM information_schema.columns WHERE table_schema='public' AND table_name='chat_requests'
   AND column_name='safe_retry_metadata'),
 'constraint',(SELECT jsonb_build_object('validated',convalidated,'definition',pg_get_constraintdef(oid))
   FROM pg_constraint WHERE conrelid='public.chat_requests'::regclass AND conname='chat_safe_retry_metadata_check'),
 'request_count',(SELECT count(*) FROM public.chat_requests),
 'metadata_rows',(SELECT count(*) FROM public.chat_requests WHERE safe_retry_metadata IS NOT NULL),
 'invalid_attempt_counts',(SELECT count(*) FROM public.chat_requests WHERE processing_attempts NOT BETWEEN 1 AND 3),
 'original_guards',(SELECT jsonb_agg(jsonb_build_object('name',conname,'validated',convalidated))
   FROM pg_constraint WHERE conrelid='public.chat_requests'::regclass
   AND conname IN ('chat_requests_state_check','chat_requests_processing_attempts_check','chat_request_fingerprint_length'))
) AS postflight;
```

Local verification: Backend unittest suite, opt-in
`FCA_SAFE_RETRY_SYNTHETIC=1 python -m unittest tests.test_chat_safe_retry -v`
inside the network-isolated disposable PostgreSQL namespace only; Android Dev/Prod
tests/lint/build; Swift standalone checks. Xcode and physical long-press/RTL/theme
acceptance remain required. No real provider requests are needed for these tests.
