-- Read-only owner verification AFTER a separately approved migration application.
SELECT table_name,column_name,data_type,is_nullable FROM information_schema.columns
WHERE table_schema='public' AND table_name IN ('chat_action_proposals','chat_context')
ORDER BY table_name,ordinal_position;
SELECT c.relname,c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relname IN ('chat_action_proposals','chat_context');
SELECT tablename,policyname,roles,cmd FROM pg_policies
WHERE schemaname='public' AND tablename IN ('chat_action_proposals','chat_context');
SELECT table_name,grantee,privilege_type FROM information_schema.role_table_grants
WHERE table_schema='public' AND table_name IN ('chat_action_proposals','chat_context')
ORDER BY table_name,grantee,privilege_type;
SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public'
AND tablename IN ('chat_action_proposals','chat_context','chat_tool_actions');
SELECT conrelid::regclass AS table_name,conname,pg_get_constraintdef(oid)
FROM pg_constraint WHERE conrelid IN ('public.chat_action_proposals'::regclass,
'public.chat_context'::regclass,'public.chat_tool_actions'::regclass);

-- Run this identity section through the Backend's actual DATABASE_URL session as
-- well as the owner's SQL console. Never copy the connection string into results.
-- Owner confirmed Backend login postgres; verify that session independently.
-- service_role must retain only CRUD on the two new tables, including no MAINTAIN.
SELECT current_database(), current_user, session_user, current_setting('server_version');
SELECT rolname, rolsuper, rolinherit, rolcanlogin, rolbypassrls
FROM pg_roles WHERE rolname IN (current_user, session_user, 'service_role', 'anon', 'authenticated');

-- Effective membership/inheritance for relevant principals, including custom roles.
SELECT principal.rolname AS principal, inherited.rolname AS member_of,
       pg_has_role(principal.oid,inherited.oid,'USAGE') AS immediately_available
FROM pg_roles principal CROSS JOIN pg_roles inherited
WHERE principal.rolname IN (current_user,session_user,'service_role','anon','authenticated')
  AND principal.oid<>inherited.oid
  AND pg_has_role(principal.oid,inherited.oid,'MEMBER')
ORDER BY 1,2;

-- Owners and FORCE RLS matter: table owners normally bypass non-forced RLS;
-- superuser/BYPASSRLS roles bypass RLS even if FORCE is enabled.
SELECT c.oid::regclass AS relation, pg_get_userbyid(c.relowner) AS owner,
       c.relrowsecurity, c.relforcerowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relname IN
 ('chat_action_proposals','chat_context','chat_requests','chat_tool_actions');

-- Effective privileges, not just direct GRANT rows. Expect browser roles to have
-- no table privileges. Verify the actual Backend principal has required CRUD.
SELECT r.rolname, c.oid::regclass AS relation, p.privilege,
       has_schema_privilege(r.oid,n.oid,'USAGE') AS schema_usage,
       has_table_privilege(r.oid,c.oid,p.privilege) AS effective_table_privilege
FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER'),('MAINTAIN')) p(privilege)
WHERE r.rolname IN (current_user,session_user,'service_role','anon','authenticated')
 AND n.nspname='public' AND c.relname IN
 ('chat_action_proposals','chat_context','chat_requests','chat_tool_actions')
ORDER BY 1,2,3;

-- Include PUBLIC and grants inherited from migration-creator defaults.
SELECT c.oid::regclass AS relation,
 CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee,
 a.privilege_type,a.is_grantable
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a
WHERE n.nspname='public' AND c.relname IN
 ('chat_action_proposals','chat_context','chat_requests','chat_tool_actions')
ORDER BY 1,2,3;
SELECT pg_get_userbyid(d.defaclrole) AS creator,
 COALESCE(n.nspname,'ALL_SCHEMAS') AS scope,d.defaclobjtype,
 CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee,
 a.privilege_type,a.is_grantable
FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
CROSS JOIN LATERAL aclexplode(d.defaclacl) a
WHERE d.defaclnamespace=0 OR n.nspname='public'
ORDER BY 1,2,3,4,5;

-- Direct column ACLs can survive table REVOKE.
SELECT table_name,column_name,grantee,privilege_type
FROM information_schema.column_privileges
WHERE table_schema='public' AND table_name IN
 ('chat_action_proposals','chat_context','chat_requests','chat_tool_actions')
ORDER BY 1,2,3,4;
SELECT schemaname,tablename,policyname,permissive,roles,cmd,qual,with_check
FROM pg_policies WHERE schemaname='public' AND tablename IN
 ('chat_action_proposals','chat_context','chat_requests','chat_tool_actions');

-- Inspect both incoming and outgoing FKs; CASCADE from an originating request
-- must be blocked by ledger->proposal RESTRICT when committed evidence exists.
SELECT conrelid::regclass AS child,confrelid::regclass AS parent,conname,
 pg_get_constraintdef(oid) AS definition
FROM pg_constraint WHERE contype='f' AND
 (conrelid IN ('public.chat_action_proposals'::regclass,'public.chat_context'::regclass,
              'public.chat_requests'::regclass,'public.chat_tool_actions'::regclass)
 OR confrelid IN ('public.chat_action_proposals'::regclass,'public.chat_context'::regclass,
                 'public.chat_requests'::regclass,'public.chat_tool_actions'::regclass))
ORDER BY 1,2,3;
SELECT tgrelid::regclass AS relation,tgname,pg_get_triggerdef(oid)
FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN
 ('public.chat_action_proposals'::regclass,'public.chat_context'::regclass,
  'public.chat_requests'::regclass,'public.chat_tool_actions'::regclass);
-- Check whether scheduled SQL exists; inspect applicable jobs privately if present.
-- Do not publish cron command text: it can contain credentials.
SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_cron') AS pg_cron_installed;

-- Must return one row with delete_policy = RESTRICT (not CASCADE).
SELECT conname, CASE confdeltype WHEN 'r' THEN 'RESTRICT' ELSE 'UNEXPECTED' END AS delete_policy
FROM pg_constraint WHERE contype='f'
 AND conrelid='public.chat_tool_actions'::regclass
 AND confrelid='public.chat_action_proposals'::regclass;
