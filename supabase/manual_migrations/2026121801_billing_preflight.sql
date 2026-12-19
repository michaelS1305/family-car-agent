-- Read-only before first apply. Expect every value true. Compare target with owner records.
BEGIN READ ONLY;
WITH required(rel,col,typ) AS (VALUES
 ('users','id','integer'),('users','family_id','integer'),('users','auth_user_id','uuid'),
 ('users','member_public_id','uuid'),('families','id','integer'),('families','created_by_user_id','integer'),
 ('chat_requests','ad_counted','boolean'),('chat_requests','ad_environment','text'),
 ('ad_user_state','policy_version','bigint'))
SELECT current_setting('server_version_num')::integer>=150000 AS supports_ddl,
 current_setting('fca.billing_environment',true) IN ('development','production') AS explicit_target,
 has_schema_privilege('public','CREATE') AS can_create,
 to_regclass('public.billing_verified_period') IS NULL AND
 to_regclass('public.billing_current_personal') IS NULL AND NOT EXISTS(
   SELECT FROM pg_constraint WHERE connamespace='public'::regnamespace
   AND conname IN ('billing_verified_order','billing_revocation_order')) AS review_names_available,
 (SELECT count(*)=3 AND bool_and(CASE WHEN rolname='service_role' THEN rolbypassrls
   ELSE NOT rolbypassrls AND NOT rolsuper END)
   FROM pg_roles WHERE rolname IN ('service_role','anon','authenticated')) AS roles_ok,
 NOT EXISTS(SELECT FROM required r WHERE NOT EXISTS(
   SELECT FROM information_schema.columns c WHERE c.table_schema='public'
   AND c.table_name=r.rel AND c.column_name=r.col AND c.data_type=r.typ)) AS prerequisites,
 NOT EXISTS(SELECT FROM pg_class WHERE relnamespace='public'::regnamespace
   AND left(relname,8)='billing_') AS no_existing_billing,
 NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public'
   AND table_name IN ('chat_requests','ad_user_state')
   AND column_name IN ('ad_epoch','ad_cycle_epoch','ad_epoch_at','ad_hold_until'))
   AND to_regprocedure('public.billing_ad_boundary()') IS NULL AS no_existing_epochs;
COMMIT;
