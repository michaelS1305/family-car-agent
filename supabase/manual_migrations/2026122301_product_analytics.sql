-- Local candidate only. Same session: set fca.analytics_environment explicitly.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='20s';
SET LOCAL search_path=pg_catalog,public;
DO $$
BEGIN
 IF coalesce(current_setting('fca.analytics_environment',true),'') NOT IN ('production','development')
 OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname='service_role' AND rolbypassrls)
 THEN RAISE EXCEPTION 'analytics preflight failed'; END IF;
END $$;
CREATE SCHEMA fca_analytics;
REVOKE ALL ON SCHEMA fca_analytics FROM PUBLIC,anon,authenticated,service_role;
ALTER TABLE public.users ADD COLUMN activation_seen boolean;
ALTER TABLE public.users ALTER COLUMN activation_seen SET DEFAULT false;

-- No text, device, session, message or external identity is stored.
CREATE TABLE fca_analytics.product_user_day(
 day_utc date NOT NULL,
 account_id integer REFERENCES public.users(id) ON DELETE CASCADE,
 first_activation boolean NOT NULL DEFAULT false,
 families integer[] NOT NULL DEFAULT '{}',
 vehicles integer[] NOT NULL DEFAULT '{}',
 created integer NOT NULL DEFAULT 0,
 changed integer NOT NULL DEFAULT 0,
 cancelled integer NOT NULL DEFAULT 0,
 chats integer NOT NULL DEFAULT 0,
 daily_hit boolean NOT NULL DEFAULT false,
 monthly_hit boolean NOT NULL DEFAULT false,
 PRIMARY KEY(day_utc,account_id)
);
CREATE INDEX product_lookup ON fca_analytics.product_user_day(account_id,day_utc);
CREATE TABLE fca_analytics.product_day(
 day_utc date NOT NULL, metric text NOT NULL CHECK(length(metric) BETWEEN 1 AND 64),
 cohort date NOT NULL CHECK(cohort<=day_utc),
 value bigint CHECK(value>=0), complete boolean NOT NULL,
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 PRIMARY KEY(day_utc,metric,cohort)
);
ALTER TABLE fca_analytics.product_user_day ENABLE ROW LEVEL SECURITY;
ALTER TABLE fca_analytics.product_day ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ALL TABLES IN SCHEMA fca_analytics FROM PUBLIC,anon,authenticated,service_role;
GRANT USAGE ON SCHEMA fca_analytics TO service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA fca_analytics TO service_role;

-- First partial day is excluded. This marker contains no user data.
INSERT INTO fca_analytics.product_day(day_utc,metric,cohort,value,complete)
 SELECT d,'start.'||current_setting('fca.analytics_environment'),d,NULL,false
 FROM (SELECT (statement_timestamp() AT TIME ZONE 'UTC')::date d) t;

CREATE FUNCTION fca_analytics.record_change() RETURNS trigger
 LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,fca_analytics AS $$
DECLARE
 d date:=(statement_timestamp() AT TIME ZONE 'UTC')::date;
 f integer; v integer; kind text; first_seen boolean:=false; activated boolean;
BEGIN
 IF TG_OP='DELETE' THEN
   -- Keep only coverage evidence for windows whose contributors are gone.
   INSERT INTO product_day(day_utc,metric,cohort,value,complete)
   SELECT day_utc,'gap',day_utc,NULL,false FROM product_user_day
    WHERE account_id=OLD.id ORDER BY day_utc ON CONFLICT DO NOTHING;
   INSERT INTO product_day(day_utc,metric,cohort,value,complete)
   VALUES (d,'vehicle_gap',d,NULL,false) ON CONFLICT DO NOTHING;
   RETURN OLD;
 END IF;
 IF TG_TABLE_NAME IN ('users','families') THEN
   INSERT INTO product_day AS p(day_utc,metric,cohort,value,complete)
   VALUES(d,'new.'||TG_TABLE_NAME,d,1,true)
   ON CONFLICT(day_utc,metric,cohort) DO UPDATE
   SET value=p.value+1,revision=p.revision+1;
   RETURN NEW;
 END IF;
 IF NEW.user_id IS NULL THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='chat_requests' THEN
   -- Only structural outcome fields. No response content is extracted.
   IF NEW.final_response IS NULL OR NEW.final_response ? 'recovery_receipt'
     OR NEW.final_response->>'status' IS DISTINCT FROM 'completed'
     OR NOT (NEW.final_response ? 'assistant_message')
     OR coalesce(NEW.final_response->'proposals','[]'::jsonb)<>'[]'::jsonb
     OR (NEW.final_response ? 'action_result' AND
         NEW.final_response#>>'{action_result,success}' IS DISTINCT FROM 'true')
   THEN RETURN NEW; END IF;
   f:=NEW.family_id; kind:='chat';
 ELSE
   IF TG_OP='INSERT' THEN
     IF NEW.status IS DISTINCT FROM 'active' THEN RETURN NEW; END IF;
     kind:='create';
   ELSIF OLD.status='active' AND NEW.status='cancelled' THEN
     IF EXISTS(SELECT FROM public.vehicles WHERE id=NEW.vehicle_id AND retired_at IS NOT NULL)
     THEN RETURN NEW; END IF;
     kind:='cancel';
   ELSIF OLD.status='active' AND NEW.status='active' AND
     (OLD.start_time,OLD.end_time,OLD.vehicle_id) IS DISTINCT FROM
     (NEW.start_time,NEW.end_time,NEW.vehicle_id) THEN kind:='change';
   ELSE RETURN NEW; END IF;
   v:=NEW.vehicle_id;
 END IF;
 -- A returning profile never needs an UPDATE on users. Keep the conditional
 -- UPDATE for the first transition, including concurrent first actions.
 SELECT coalesce(f,family_id),activation_seen INTO f,activated FROM public.users WHERE id=NEW.user_id;
 IF activated IS FALSE THEN
   UPDATE public.users SET activation_seen=true WHERE id=NEW.user_id AND activation_seen IS FALSE;
   first_seen:=FOUND;
 END IF;
 INSERT INTO product_user_day AS p(day_utc,account_id,first_activation,families,vehicles,created,changed,cancelled,chats)
 VALUES(d,NEW.user_id,first_seen,array_remove(ARRAY[f],NULL),array_remove(ARRAY[v],NULL),
  (kind='create')::int,(kind='change')::int,(kind='cancel')::int,(kind='chat')::int)
 ON CONFLICT(day_utc,account_id) DO UPDATE SET
 first_activation=p.first_activation OR excluded.first_activation,
 families=CASE WHEN f IS NULL OR f=ANY(p.families) THEN p.families ELSE array_append(p.families,f) END,
 vehicles=CASE WHEN v IS NULL OR v=ANY(p.vehicles) THEN p.vehicles ELSE array_append(p.vehicles,v) END,
 created=p.created+excluded.created,changed=p.changed+excluded.changed,
 cancelled=p.cancelled+excluded.cancelled,chats=p.chats+excluded.chats;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION fca_analytics.record_change() FROM PUBLIC,anon,authenticated;
CREATE TRIGGER product_profile AFTER INSERT ON public.users FOR EACH ROW
 WHEN (NEW.auth_user_id IS NOT NULL) EXECUTE FUNCTION fca_analytics.record_change();
CREATE TRIGGER product_family AFTER INSERT ON public.families FOR EACH ROW EXECUTE FUNCTION fca_analytics.record_change();
CREATE TRIGGER product_purge BEFORE DELETE ON public.users FOR EACH ROW EXECUTE FUNCTION fca_analytics.record_change();
CREATE TRIGGER product_reservation AFTER INSERT OR UPDATE OF status,start_time,end_time,vehicle_id ON public.reservations
 FOR EACH ROW EXECUTE FUNCTION fca_analytics.record_change();
CREATE TRIGGER product_chat AFTER UPDATE OF status ON public.chat_requests FOR EACH ROW
 WHEN (NEW.status='completed' AND OLD.status IS DISTINCT FROM NEW.status)
 EXECUTE FUNCTION fca_analytics.record_change();
-- Free quota coverage: retain a threshold crossing, not prompts, request ids or costs.
-- Re-evaluate on cancellation before financial linkage expires.
CREATE FUNCTION fca_analytics.quota_change() RETURNS trigger
 LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,fca_analytics AS $$
DECLARE
 n bigint; m bigint; cap integer; monthly integer;
BEGIN
 IF NEW.user_id IS NULL OR NEW.chat_request_id IS NULL OR NEW.quota_day IS NULL
    OR NEW.quota_day < (statement_timestamp() AT TIME ZONE 'UTC')::date-32
    OR NOT EXISTS(SELECT FROM product_day WHERE metric='start.'||NEW.environment)
 THEN RETURN NEW; END IF;
 SELECT daily_messages,monthly_messages INTO cap,monthly FROM public.ai_budget_policies WHERE environment=NEW.environment;
 IF NOT FOUND THEN RETURN NEW; END IF;
 SELECT count(DISTINCT chat_request_id) FILTER(WHERE quota_day=NEW.quota_day),count(DISTINCT chat_request_id)
 INTO n,m FROM public.ai_provider_calls WHERE environment=NEW.environment AND user_id=NEW.user_id
 AND quota_month=NEW.quota_month AND state<>'cancelled';
 IF TG_OP='UPDATE' AND m<monthly THEN
   UPDATE product_user_day SET monthly_hit=false WHERE account_id=NEW.user_id
   AND day_utc>=NEW.quota_month AND day_utc<NEW.quota_month+interval '1 month' AND monthly_hit;
 END IF;
 IF n>=cap OR m>=monthly OR TG_OP='UPDATE' THEN
   INSERT INTO product_user_day AS p(day_utc,account_id,daily_hit,monthly_hit)
   VALUES(NEW.quota_day,NEW.user_id,n>=cap,m>=monthly)
   ON CONFLICT(day_utc,account_id) DO UPDATE SET daily_hit=excluded.daily_hit,monthly_hit=excluded.monthly_hit
   WHERE (p.daily_hit,p.monthly_hit) IS DISTINCT FROM (excluded.daily_hit,excluded.monthly_hit);
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION fca_analytics.quota_change() FROM PUBLIC,anon,authenticated;
CREATE TRIGGER product_quota AFTER INSERT ON public.ai_provider_calls FOR EACH ROW
 WHEN (NEW.state<>'cancelled') EXECUTE FUNCTION fca_analytics.quota_change();
CREATE TRIGGER product_quota_cancel AFTER UPDATE OF state ON public.ai_provider_calls FOR EACH ROW
 WHEN (NEW.state='cancelled' AND OLD.state IS DISTINCT FROM NEW.state) EXECUTE FUNCTION fca_analytics.quota_change();
-- Guard against accidental publication rewrites, including suppressed cells.
CREATE FUNCTION fca_analytics.freeze_release() RETURNS trigger
 LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
BEGIN
 IF (OLD.metric LIKE 'release.%' OR OLD.metric LIKE 'scope.%') AND
    (TG_OP='UPDATE' OR OLD.day_utc >= (statement_timestamp() AT TIME ZONE 'UTC')::date-interval '13 months')
 THEN RAISE EXCEPTION 'immutable publication'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF (NEW.metric LIKE 'release.%' OR NEW.metric LIKE 'scope.%') THEN RAISE EXCEPTION 'immutable publication'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION fca_analytics.freeze_release() FROM PUBLIC,anon,authenticated;
CREATE TRIGGER immutable_release BEFORE UPDATE OR DELETE ON fca_analytics.product_day
 FOR EACH ROW EXECUTE FUNCTION fca_analytics.freeze_release();
COMMIT;
