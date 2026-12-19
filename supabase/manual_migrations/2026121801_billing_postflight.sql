-- Read-only immediately after initial deployment, before enabling or provisioning.
BEGIN READ ONLY;
WITH expected(name) AS (VALUES
 ('billing_plus_limits'),
 ('billing_accounts'),
 ('billing_products'),
 ('billing_subscriptions'),
 ('billing_operations'),
 ('billing_selections'),
 ('billing_events'),
 ('billing_deliveries'),
 ('billing_transactions'),
 ('billing_periods'),
 ('billing_seats')),
 objects AS (SELECT c.* FROM expected e JOIN pg_class c ON c.relname=e.name
 WHERE c.relnamespace='public'::regnamespace AND c.relkind='r')
SELECT count(*)=11 AS all_tables,
 bool_and(relrowsecurity) AS rls_enabled,
 (SELECT count(*)=2 FROM pg_constraint WHERE conrelid='public.billing_transactions'::regclass
   AND contype='c' AND convalidated AND conname IN ('billing_verified_order','billing_revocation_order')
   AND CASE conname WHEN 'billing_verified_order' THEN pg_get_constraintdef(oid) LIKE '%verified_at >= purchased_at%'
       ELSE pg_get_constraintdef(oid) LIKE '%revoked_at IS NULL%transaction_status%verified%revoked_at <= verified_at%' END)
   AS evidence_checks,
 EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.billing_current_personal')
   AND indrelid='public.billing_subscriptions'::regclass AND indisvalid AND indisready
   AND pg_get_indexdef(indexrelid,1,true)='billing_account_id'
   AND pg_get_expr(indpred,indrelid) LIKE '%family_id IS NULL%access_status%active%grace%pending%')
   AS current_personal_index,
 EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.billing_verified_period')
   AND indrelid='public.billing_transactions'::regclass AND indisvalid AND indisready AND indnkeyatts=3
   AND pg_get_indexdef(indexrelid,1,true)='subscription_id'
   AND pg_get_indexdef(indexrelid,2,true)='product_id'
   AND pg_get_indexdef(indexrelid,3,true)='expires_at'
   AND pg_get_expr(indpred,indrelid) LIKE '%transaction_status%verified%revoked_at IS NULL%')
   AS verified_period_index,
 EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public'
   AND table_name='billing_operations' AND column_name='source_version' AND data_type='bigint')
   AS approval_version,
 EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid='public.billing_operations'::regclass
   AND t.tgname='billing_operation_scope' AND t.tgenabled='O'
   AND pg_get_functiondef(t.tgfoid) LIKE '%purchase%restore%change%user_id=NEW.initiator_user_id%FOR SHARE%')
   AS payer_guard,
 bool_and(NOT has_any_column_privilege('anon',oid,'SELECT,INSERT,UPDATE,REFERENCES')
  AND NOT has_any_column_privilege('authenticated',oid,'SELECT,INSERT,UPDATE,REFERENCES')
  AND NOT has_table_privilege('anon',oid,'DELETE,TRUNCATE,TRIGGER')
  AND NOT has_table_privilege('authenticated',oid,'DELETE,TRUNCATE,TRIGGER')) AS clients_blocked,
 bool_and(has_table_privilege('service_role',oid,'SELECT')
   AND NOT has_table_privilege('service_role',oid,'DELETE,TRUNCATE,TRIGGER')
   AND (has_table_privilege('service_role',oid,'INSERT') =
     (relname NOT IN ('billing_products','billing_plus_limits')))) AS server_access,
 NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid IN (SELECT oid FROM objects) AND NOT convalidated) AS validated,
 NOT EXISTS(SELECT FROM pg_index WHERE indrelid IN (SELECT oid FROM objects) AND NOT indisvalid) AS valid_indexes,
 (SELECT count(*)=12 AND count(*) FILTER (WHERE tgfoid='public.billing_ad_boundary()'::regprocedure)=4
    FROM pg_trigger WHERE tgrelid IN (SELECT oid FROM objects)
   AND NOT tgisinternal AND tgenabled='O') AS guards_enabled,
 (SELECT count(*)=1 AND bool_and(NOT enabled AND environment=current_setting('fca.billing_environment',true)
   AND daily_messages IS NULL AND monthly_messages IS NULL) FROM public.billing_plus_limits) AS disabled_target,
 NOT EXISTS(TABLE public.billing_accounts)
 AND NOT EXISTS(TABLE public.billing_products)
 AND NOT EXISTS(TABLE public.billing_subscriptions)
 AND NOT EXISTS(TABLE public.billing_operations)
 AND NOT EXISTS(TABLE public.billing_selections)
 AND NOT EXISTS(TABLE public.billing_events)
 AND NOT EXISTS(TABLE public.billing_deliveries)
 AND NOT EXISTS(TABLE public.billing_transactions)
 AND NOT EXISTS(TABLE public.billing_periods)
 AND NOT EXISTS(TABLE public.billing_seats) AS empty_billing,
 NOT EXISTS(SELECT FROM public.chat_requests WHERE ad_epoch IS DISTINCT FROM 0)
 AND NOT EXISTS(SELECT FROM public.ad_user_state WHERE ad_epoch IS DISTINCT FROM 0
   OR ad_cycle_epoch IS DISTINCT FROM 0 OR ad_epoch_at IS NOT NULL OR ad_hold_until IS NOT NULL) AS free_epochs
FROM objects;
COMMIT;
