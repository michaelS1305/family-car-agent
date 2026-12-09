-- Manual rollout only. No existing identity receives consent.
BEGIN;
CREATE TABLE public.ai_consents (
 auth_user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
 state text NOT NULL DEFAULT 'undecided' CHECK(state IN ('undecided','granted','declined','revoked')),
 notice_version text,
 revision bigint NOT NULL DEFAULT 0 CHECK(revision>=0),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK((state='undecided' AND notice_version IS NULL AND revision=0) OR
       (state<>'undecided' AND notice_version IS NOT NULL AND revision>0))
);
CREATE TABLE public.ai_consent_events (
 auth_user_id uuid NOT NULL REFERENCES public.ai_consents(auth_user_id) ON DELETE CASCADE,
 operation_id uuid NOT NULL,
 state text NOT NULL CHECK(state IN ('granted','declined','revoked')),
 notice_version text NOT NULL,
 expected_revision bigint NOT NULL CHECK(expected_revision>=0),
 decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(auth_user_id,operation_id),
 UNIQUE(auth_user_id,expected_revision)
);
ALTER TABLE public.ai_consents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_consent_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.ai_consents,public.ai_consent_events FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.ai_consents TO service_role;
GRANT SELECT,INSERT,DELETE ON public.ai_consent_events TO service_role;
COMMIT;
