-- Owner-run only. No backfill or retroactive retry eligibility.
BEGIN;
DO $preflight$
BEGIN
 IF to_regclass('public.chat_requests') IS NULL
    OR to_regclass('public.chat_context') IS NULL
    OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.chat_requests'::regclass AND conname='chat_requests_state_check')
    OR NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='chat_requests' AND column_name='retry_until')
    OR EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='chat_requests' AND column_name='safe_retry_metadata') THEN
   RAISE EXCEPTION 'Safe retry preflight failed';
 END IF;
END $preflight$;
ALTER TABLE public.chat_requests ADD COLUMN safe_retry_metadata jsonb NULL;
ALTER TABLE public.chat_requests ADD CONSTRAINT chat_safe_retry_metadata_check CHECK (
 safe_retry_metadata IS NULL OR (
 jsonb_typeof(safe_retry_metadata)='object'
 AND safe_retry_metadata ?& ARRAY['version','phase','reason','attempt','context_revision','accepted_from']
 AND safe_retry_metadata - ARRAY['version','phase','reason','attempt','context_revision','accepted_from'] = '{}'::jsonb
 AND safe_retry_metadata->'version'='1'::jsonb
 AND safe_retry_metadata->>'phase' IN ('eligible','accepted')
 AND safe_retry_metadata->>'reason'='AGENT_INPUT_LIMIT'
 AND (safe_retry_metadata->>'attempt') ~ '^[1-3]$'
 AND jsonb_typeof(safe_retry_metadata->'attempt')='number'
 AND (safe_retry_metadata->>'attempt')::int<=processing_attempts
 AND (safe_retry_metadata->>'context_revision') ~ '^[0-9]{1,18}$'
 AND jsonb_typeof(safe_retry_metadata->'context_revision')='number'
 AND (safe_retry_metadata->'accepted_from'='null'::jsonb OR safe_retry_metadata->'accepted_from' IN ('1'::jsonb,'2'::jsonb))
 AND (safe_retry_metadata->>'phase'<>'accepted' OR
      (safe_retry_metadata->'accepted_from'=safe_retry_metadata->'attempt'
       AND (safe_retry_metadata->>'attempt')::int<processing_attempts))
 ) IS TRUE);
COMMIT;
