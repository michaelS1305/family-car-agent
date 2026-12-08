-- Additive, disabled infrastructure. Run once after chat_history_recovery.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
DO $$ BEGIN
 IF to_regclass('public.chat_requests') IS NULL OR NOT EXISTS (
   SELECT 1 FROM information_schema.columns WHERE table_schema='public'
   AND table_name='chat_requests' AND column_name='content_removed_at') THEN
   RAISE EXCEPTION 'chat_history_recovery prerequisite missing';
 END IF;
END $$;
CREATE TABLE public.ad_policies (
 environment text PRIMARY KEY CHECK(environment IN ('development','production')),
 mode text NOT NULL DEFAULT 'off' CHECK(mode IN ('off','test','commercial')),
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 frequency integer NOT NULL DEFAULT 2 CHECK(frequency BETWEEN 1 AND 1000),
 permit_seconds integer NOT NULL DEFAULT 300 CHECK(permit_seconds BETWEEN 1 AND 300),
 effective_at timestamptz NOT NULL DEFAULT clock_timestamp() CHECK(isfinite(effective_at)),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Every operational change is a new cycle; no silent reactivation of old grants.
CREATE FUNCTION public.ad_policy_version_guard() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.environment<>OLD.environment OR NEW.version<=OLD.version
    OR NEW.effective_at<clock_timestamp() THEN
   RAISE EXCEPTION 'New policy requires increasing version and non-past effective_at';
 END IF;
 NEW.updated_at=clock_timestamp();
 RETURN NEW;
END $$;
CREATE TRIGGER ad_policy_version_guard BEFORE UPDATE ON public.ad_policies
 FOR EACH ROW EXECUTE FUNCTION public.ad_policy_version_guard();
CREATE TABLE public.ad_user_state (
 environment text NOT NULL REFERENCES public.ad_policies(environment) ON DELETE RESTRICT,
 user_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
 policy_version bigint NOT NULL CHECK(policy_version>0),
 completed_count bigint NOT NULL DEFAULT 0 CHECK(completed_count>=0),
 cycle_count integer NOT NULL DEFAULT 0 CHECK(cycle_count>=0),
 PRIMARY KEY(environment,user_id)
);
ALTER TABLE public.chat_requests
 ADD COLUMN ad_environment text CHECK(ad_environment IN ('development','production')),
 ADD COLUMN ad_policy_version bigint,
 ADD COLUMN ad_counted boolean NOT NULL DEFAULT false,
 ADD COLUMN ad_opportunity_id uuid,
 ADD COLUMN ad_claimed_at timestamptz,
 ADD COLUMN ad_permit_expires_at timestamptz,
 ADD CONSTRAINT chat_ads_metadata_check CHECK (
   (ad_environment IS NULL)=(ad_policy_version IS NULL)
   AND (ad_policy_version IS NULL OR ad_policy_version>0)
   AND (NOT ad_counted OR ad_environment IS NOT NULL)
   AND (ad_opportunity_id IS NULL OR ad_counted)
   AND ((ad_claimed_at IS NULL)=(ad_permit_expires_at IS NULL))
   AND (ad_claimed_at IS NULL OR (ad_opportunity_id IS NOT NULL
     AND isfinite(ad_claimed_at) AND isfinite(ad_permit_expires_at)
     AND ad_permit_expires_at>ad_claimed_at
     AND ad_permit_expires_at<=ad_claimed_at+interval '5 minutes'))
 );
CREATE UNIQUE INDEX chat_ads_opportunity_key ON public.chat_requests(ad_opportunity_id)
 WHERE ad_opportunity_id IS NOT NULL;
CREATE INDEX chat_ads_uncounted_idx ON public.chat_requests(user_id,ad_environment,completed_at,id)
 WHERE ad_environment IS NOT NULL AND NOT ad_counted;
ALTER TABLE public.ad_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ad_user_state ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.ad_policies,public.ad_user_state FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.ad_policies,public.ad_user_state TO service_role;
REVOKE ALL ON FUNCTION public.ad_policy_version_guard() FROM PUBLIC,anon,authenticated;
INSERT INTO public.ad_policies(environment) VALUES('development'),('production');
COMMIT;
