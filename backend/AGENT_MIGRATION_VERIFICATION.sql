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
