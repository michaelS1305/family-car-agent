-- Read-only owner verification. No credentials or user data returned.
BEGIN READ ONLY;
SELECT current_user,current_setting('server_version') AS server_version;
SELECT c.relname,c.relrowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relname IN
 ('ai_capacity_policies','ai_call_permits','ai_budget_policies','ai_budget_periods','ai_provider_calls');
SELECT conrelid::regclass,conname,pg_get_constraintdef(oid)
FROM pg_constraint WHERE conrelid IN
 ('public.ai_capacity_policies'::regclass,'public.ai_call_permits'::regclass,
  'public.ai_budget_policies'::regclass,'public.ai_budget_periods'::regclass,'public.ai_provider_calls'::regclass)
ORDER BY conrelid::regclass::text,conname;
SELECT r.rolname,t.name,p.privilege,has_table_privilege(r.rolname,t.name,p.privilege) AS effective
FROM pg_roles r CROSS JOIN (VALUES ('public.ai_capacity_policies'),('public.ai_call_permits'),
 ('public.ai_budget_policies'),('public.ai_budget_periods'),('public.ai_provider_calls')) t(name)
CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER'),('MAINTAIN')) p(privilege)
WHERE r.rolname IN ('anon','authenticated','service_role',current_user)
ORDER BY r.rolname,t.name,p.privilege;
SELECT environment,enabled,monthly_budget_nano,daily_messages,monthly_messages FROM public.ai_budget_policies;
SELECT environment,state,count(*) FROM public.ai_provider_calls GROUP BY environment,state;
ROLLBACK;
