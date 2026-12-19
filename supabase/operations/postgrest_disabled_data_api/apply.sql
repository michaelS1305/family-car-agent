-- FUTURE DEVELOPMENT ONLY. Confirm project, disabled switch, hooks and approval first.
BEGIN;
SET LOCAL lock_timeout = '3s';
DO $guard$
DECLARE
  target pg_namespace%ROWTYPE;
BEGIN
  IF EXISTS (SELECT FROM pg_namespace WHERE nspname IN
             ('pgrst_no_exposed_schemas','pg_pgrst_no_exposed_schemas'))
     OR EXISTS (SELECT FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) u(v)
                WHERE s.setrole IN (0,'authenticator'::regrole::oid)
                  AND split_part(v,'=',1)='pgrst.db_schemas')
     OR EXISTS (SELECT FROM pg_stat_activity WHERE usename='authenticator'
                AND datname IS DISTINCT FROM current_database()) THEN
    RAISE EXCEPTION 'Baseline changed. Stop and repeat review';
  END IF;
  CREATE SCHEMA pgrst_no_exposed_schemas;
  SELECT * INTO STRICT target FROM pg_namespace WHERE nspname='pgrst_no_exposed_schemas';
  IF target.nspowner<>current_user::regrole::oid
     OR EXISTS (SELECT FROM aclexplode(coalesce(target.nspacl,acldefault('n',target.nspowner))) a
                WHERE a.grantee<>target.nspowner)
     OR EXISTS (SELECT FROM pg_depend WHERE refclassid='pg_namespace'::regclass
                AND refobjid=target.oid)
     OR has_schema_privilege('anon',target.oid,'CREATE')
     OR has_schema_privilege('authenticated',target.oid,'CREATE') THEN
    RAISE EXCEPTION 'Unexpected schema privileges, owner or dependencies';
  END IF;
  ALTER ROLE authenticator SET pgrst.db_schemas = 'pgrst_no_exposed_schemas';
  NOTIFY pgrst;
END;
$guard$;
COMMIT;
