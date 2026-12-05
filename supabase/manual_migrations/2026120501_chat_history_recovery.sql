-- Additive preparation. Deploy compatible Backend everywhere BEFORE enabling
-- FCA_CHAT_RECOVERY_V2=true. Do not roll back to an old writer after retention.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
LOCK TABLE public.chat_requests, public.conversation_messages IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM public.conversation_messages WHERE
   created_at IS NULL OR created_at !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
   OR NOT pg_input_is_valid(created_at,'timestamp with time zone')) THEN
   RAISE EXCEPTION 'Chat timestamp preflight failed';
 END IF;
END $$;
ALTER TABLE public.conversation_messages ADD COLUMN occurred_at timestamptz;
UPDATE public.conversation_messages SET occurred_at=created_at::timestamptz;
ALTER TABLE public.conversation_messages ALTER COLUMN occurred_at SET NOT NULL;
CREATE FUNCTION public.chat_message_clock() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,public AS $$ BEGIN
 IF NEW.created_at !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' THEN RAISE EXCEPTION 'Explicit chat timezone required'; END IF;
 NEW.occurred_at := NEW.created_at::timestamptz;
 RETURN NEW;
END $$;
CREATE TRIGGER chat_message_clock BEFORE INSERT OR UPDATE OF created_at
 ON public.conversation_messages FOR EACH ROW EXECUTE FUNCTION public.chat_message_clock();
CREATE INDEX conversation_messages_week_idx ON public.conversation_messages(user_id,occurred_at DESC,id DESC);
CREATE INDEX conversation_messages_retention_idx ON public.conversation_messages(occurred_at,id);
ALTER TABLE public.chat_requests
 ADD COLUMN fingerprint_version smallint NOT NULL DEFAULT 1 CHECK(fingerprint_version=1),
 ADD COLUMN request_fingerprint bytea,
 ADD COLUMN client_started_at timestamptz,
 ADD COLUMN retry_until timestamptz,
 ADD COLUMN content_removed_at timestamptz;
UPDATE public.chat_requests SET request_fingerprint=sha256(convert_to(original_message,'UTF8')),retry_until=created_at+interval '1 hour';
ALTER TABLE public.chat_requests ALTER COLUMN retry_until SET NOT NULL;
ALTER TABLE public.chat_requests ALTER COLUMN request_fingerprint SET NOT NULL;
ALTER TABLE public.chat_requests ADD CONSTRAINT chat_request_fingerprint_length CHECK(octet_length(request_fingerprint)=32);
ALTER TABLE public.chat_requests DROP CONSTRAINT chat_requests_message_check;
ALTER TABLE public.chat_requests ALTER COLUMN original_message DROP NOT NULL;
ALTER TABLE public.chat_requests ADD CONSTRAINT chat_requests_message_check CHECK(
 (content_removed_at IS NULL AND original_message IS NOT NULL AND char_length(btrim(original_message)) BETWEEN 1 AND 4000)
 OR (content_removed_at IS NOT NULL AND original_message IS NULL AND status IN ('completed','failed')));
-- Old writers remain compatible during preparation; immutable fingerprint and
-- start time prevent a retry from extending its first accepted processing window.
CREATE FUNCTION public.chat_request_fingerprint() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,public AS $$ BEGIN
 IF TG_OP='INSERT' THEN
   NEW.client_started_at := COALESCE(NEW.client_started_at,NULLIF(current_setting('fca.chat_started_at',true),'')::timestamptz);
   NEW.retry_until := LEAST(NEW.created_at,COALESCE(NEW.client_started_at,NEW.created_at))+interval '1 hour';
   NEW.request_fingerprint := sha256(convert_to(NEW.original_message,'UTF8'));
 ELSE
   IF NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint
      OR NEW.retry_until IS DISTINCT FROM OLD.retry_until
      OR NEW.created_at IS DISTINCT FROM OLD.created_at
      OR NEW.client_started_at IS DISTINCT FROM OLD.client_started_at
      OR (OLD.original_message IS NOT NULL AND NEW.original_message IS NOT NULL AND NEW.original_message<>OLD.original_message)
      OR (OLD.content_removed_at IS NOT NULL AND (NEW.original_message IS NOT NULL OR NEW.content_removed_at IS NULL)) THEN
     RAISE EXCEPTION 'Immutable chat request';
   END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER chat_request_fingerprint BEFORE INSERT OR UPDATE ON public.chat_requests
 FOR EACH ROW EXECUTE FUNCTION public.chat_request_fingerprint();
CREATE INDEX chat_request_retention_idx ON public.chat_requests(created_at,id) WHERE content_removed_at IS NULL;
CREATE INDEX chat_request_recovery_idx ON public.chat_requests(retry_until,id) WHERE status='processing';
CREATE INDEX chat_context_retention_idx ON public.chat_context(updated_at,user_id,family_id);
REVOKE ALL ON FUNCTION public.chat_message_clock(),public.chat_request_fingerprint() FROM PUBLIC,anon,authenticated;
COMMIT;
