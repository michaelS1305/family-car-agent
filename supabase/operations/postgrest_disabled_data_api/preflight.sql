-- Development SQL Editor. One catalog-only SELECT. Keep the result private.
-- Reuse after an approved change and rollback. This cannot read the Dashboard switch.
WITH roles AS (
  SELECT rolname, oid, rolsuper, rolbypassrls, rolcanlogin
  FROM pg_roles WHERE rolname IN ('authenticator','anon','authenticated','service_role')
), settings AS (
  SELECT CASE WHEN s.setrole = 0 THEN 'all' ELSE 'authenticator' END AS role_scope,
         CASE WHEN s.setdatabase = 0 THEN 'all'
              WHEN s.setdatabase = (SELECT oid FROM pg_database WHERE datname=current_database())
              THEN 'current' ELSE 'other' END AS db_scope,
         split_part(cfg,'=',1) AS setting,
         CASE WHEN split_part(cfg,'=',1) = 'pgrst.db_schemas'
              THEN substr(cfg,position('=' in cfg)+1) ELSE '[configured]' END AS value
  FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) AS u(cfg)
  WHERE (s.setrole=0 OR s.setrole=(SELECT oid FROM roles WHERE rolname='authenticator'))
    AND cfg LIKE 'pgrst.%'
), ns AS (
  SELECT * FROM pg_namespace
  WHERE nspname IN ('pgrst_no_exposed_schemas','pg_pgrst_no_exposed_schemas',
                    'public','auth','storage','realtime','graphql_public')
), target AS (
  SELECT * FROM ns WHERE nspname='pgrst_no_exposed_schemas'
), access_matrix AS (
  SELECT n.nspname, r.rolname,
         has_schema_privilege(r.oid,n.oid,'USAGE') AS can_use,
         has_schema_privilege(r.oid,n.oid,'CREATE') AS can_create
  FROM ns n CROSS JOIN roles r
), acl_summary AS (
  SELECT n.nspname, n.nspowner=current_user::regrole::oid AS owned_by_current_role,
         md5(n.nspowner::text || ':' || coalesce(n.nspacl::text,'default')) AS acl_fingerprint,
         EXISTS (SELECT FROM aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
                 WHERE a.grantee=0 AND a.privilege_type='CREATE') AS public_create
  FROM ns n
)
SELECT now() AT TIME ZONE 'UTC' AS checked_utc,
       EXISTS(SELECT FROM roles WHERE rolname='authenticator') AS authenticator_exists,
       has_database_privilege(current_database(),'CREATE') AS operator_can_create_schema,
       EXISTS(SELECT FROM target) AS target_exists,
       EXISTS(SELECT FROM ns WHERE nspname='pg_pgrst_no_exposed_schemas') AS placeholder_exists,
       (SELECT count(*) FROM pg_depend d JOIN target t ON d.refobjid=t.oid
         WHERE d.refclassid='pg_namespace'::regclass) AS target_dependencies,
       (SELECT count(*) FROM pg_stat_activity WHERE usename='authenticator'
          AND datname IS DISTINCT FROM current_database()) AS other_db_sessions,
       (SELECT count(*) FROM pg_stat_activity WHERE usename='authenticator'
          AND datname=current_database()) AS current_db_sessions,
       (SELECT count(*) FROM pg_event_trigger WHERE evtenabled <> 'D'
          AND (evttags IS NULL OR 'CREATE SCHEMA'=ANY(evttags))) AS possible_ddl_hooks,
       coalesce((SELECT jsonb_agg(to_jsonb(s) ORDER BY role_scope,db_scope,setting)
                 FROM settings s),'[]'::jsonb) AS stored_settings,
       (SELECT jsonb_agg(to_jsonb(r)-'oid' ORDER BY rolname) FROM roles r) AS role_flags,
       (SELECT jsonb_agg(to_jsonb(a) ORDER BY nspname) FROM acl_summary a) AS schema_baseline,
       (SELECT jsonb_agg(to_jsonb(m) ORDER BY nspname,rolname) FROM access_matrix m) AS access_matrix;
