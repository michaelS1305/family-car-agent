-- Coordinated cutover only: drain/stop old API and deletion workers first.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.gemini_capacity_policies RENAME TO ai_capacity_policies;
ALTER TABLE public.gemini_call_permits RENAME TO ai_call_permits;
INSERT INTO public.ai_capacity_policies(capacity_pool,max_concurrency,updated_at)
SELECT 'ai-default',max_concurrency,updated_at FROM public.ai_capacity_policies WHERE capacity_pool='gemini-default';
UPDATE public.ai_call_permits SET capacity_pool='ai-default' WHERE capacity_pool='gemini-default';
DELETE FROM public.ai_capacity_policies WHERE capacity_pool='gemini-default';
ALTER INDEX public.gemini_call_permits_pool_expiry_idx RENAME TO ai_call_permits_pool_expiry_idx;
DO $names$
DECLARE r record;
BEGIN
 FOR r IN SELECT conrelid::regclass AS relation,conname FROM pg_constraint
   WHERE conrelid IN ('public.ai_capacity_policies'::regclass,'public.ai_call_permits'::regclass)
   AND conname LIKE 'gemini\_%' ESCAPE '\'
 LOOP
   EXECUTE format('ALTER TABLE %s RENAME CONSTRAINT %I TO %I',r.relation,r.conname,regexp_replace(r.conname,'^gemini_','ai_'));
 END LOOP;
END
$names$;

CREATE TABLE public.ai_budget_policies (
 environment text PRIMARY KEY CHECK(environment IN ('development','production')),
 enabled boolean NOT NULL DEFAULT false,
 monthly_budget_nano bigint NOT NULL CHECK(monthly_budget_nano > 0),
 daily_messages integer NOT NULL CHECK(daily_messages > 0),
 monthly_messages integer NOT NULL CHECK(monthly_messages > 0),
 updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE public.ai_budget_periods (
 environment text NOT NULL REFERENCES public.ai_budget_policies(environment) ON DELETE RESTRICT,
 month date NOT NULL CHECK(isfinite(month) AND extract(day FROM month)=1),
 settled_nano bigint NOT NULL DEFAULT 0 CHECK(settled_nano >= 0),
 PRIMARY KEY(environment,month)
);
CREATE TABLE public.ai_provider_calls (
 call_id uuid PRIMARY KEY,
 environment text NOT NULL REFERENCES public.ai_budget_policies(environment) ON DELETE RESTRICT,
 chat_request_id bigint REFERENCES public.chat_requests(id) ON DELETE SET NULL,
 user_id integer REFERENCES public.users(id) ON DELETE SET NULL,
 attempt_token uuid,
 budget_month date NOT NULL,
 quota_day date NOT NULL CHECK(isfinite(quota_day)),
 quota_month date NOT NULL CHECK(isfinite(quota_month) AND extract(day FROM quota_month)=1),
 reserved_nano bigint NOT NULL CHECK(reserved_nano > 0),
 settled_nano bigint CHECK(settled_nano >= 0),
 pricing_version text NOT NULL,
 provider text NOT NULL DEFAULT 'openai' CHECK(provider='openai'),
 model text NOT NULL DEFAULT 'gpt-6.1-sol',
 reasoning text NOT NULL DEFAULT 'low',
 service_tier text NOT NULL DEFAULT 'default',
 input_rate bigint NOT NULL CHECK(input_rate>0),
 read_rate bigint NOT NULL CHECK(read_rate>=0),
 write_rate bigint NOT NULL CHECK(write_rate>0),
 output_rate bigint NOT NULL CHECK(output_rate>0),
 state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','dispatched','unknown','settled','cancelled')),
 usage jsonb,
 created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP CHECK(isfinite(created_at)),
 finished_at timestamptz CHECK(isfinite(finished_at)),
 UNIQUE(chat_request_id,attempt_token),
 FOREIGN KEY(environment,budget_month) REFERENCES public.ai_budget_periods(environment,month) ON DELETE RESTRICT,
 CHECK((state='settled')=(settled_nano IS NOT NULL)),
 CHECK((state='settled')=(usage IS NOT NULL)),
 CHECK((state IN ('settled','cancelled'))=(finished_at IS NOT NULL)),
 CHECK(finished_at IS NULL OR finished_at>=created_at)
);
CREATE INDEX ai_provider_calls_quota_idx ON public.ai_provider_calls(environment,user_id,quota_month,quota_day,chat_request_id);
CREATE INDEX ai_provider_calls_open_idx ON public.ai_provider_calls(environment) WHERE state IN ('reserved','dispatched','unknown');
CREATE INDEX ai_provider_calls_retention_idx ON public.ai_provider_calls(finished_at) WHERE state IN ('settled','cancelled');
ALTER TABLE public.ai_budget_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_budget_periods ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_provider_calls ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_capacity_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_call_permits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.ai_capacity_policies,public.ai_call_permits FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.ai_capacity_policies,public.ai_call_permits TO service_role;
REVOKE ALL ON public.ai_budget_policies,public.ai_budget_periods,public.ai_provider_calls FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.ai_budget_policies,public.ai_budget_periods,public.ai_provider_calls TO service_role;
-- No policy seed: owner supplies environment policy separately; absent policy blocks inference.
COMMIT;
