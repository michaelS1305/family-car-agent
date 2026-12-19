-- Step 2 only after verified reload, disabled API and successful rollback.
-- Replace NULL locally with the target_oid recorded immediately after application.
BEGIN;
SET LOCAL lock_timeout = '3s';
DO $guard$
DECLARE
  expected_oid constant oid := NULL;
BEGIN
  IF expected_oid IS NULL OR NOT EXISTS (SELECT FROM pg_namespace
      WHERE oid=expected_oid AND nspname='pgrst_no_exposed_schemas'
        AND nspowner=current_user::regrole::oid)
     OR EXISTS (SELECT FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) u(v)
                WHERE s.setrole IN (0,'authenticator'::regrole::oid)
                  AND split_part(v,'=',1)='pgrst.db_schemas')
     OR EXISTS (SELECT FROM pg_depend WHERE refclassid='pg_namespace'::regclass
                AND refobjid=expected_oid) THEN
    RAISE EXCEPTION 'Check schema identity, dependencies and configuration';
  END IF;
  DROP SCHEMA pgrst_no_exposed_schemas RESTRICT;
END;
$guard$;
COMMIT;
