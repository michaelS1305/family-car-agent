-- Step 1 only. Requires recorded absence of overrides and the same project.
BEGIN;
SET LOCAL lock_timeout = '3s';
DO $guard$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_db_role_setting WHERE setdatabase=0
                 AND setrole='authenticator'::regrole::oid
                 AND 'pgrst.db_schemas=pgrst_no_exposed_schemas'=ANY(setconfig))
     OR (SELECT count(*) FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) u(v)
         WHERE s.setrole IN (0,'authenticator'::regrole::oid)
         AND split_part(v,'=',1)='pgrst.db_schemas')<>1 THEN
    RAISE EXCEPTION 'Override absent or changed. Do not reset';
  END IF;
  ALTER ROLE authenticator RESET pgrst.db_schemas;
  NOTIFY pgrst;
END;
$guard$;
COMMIT;
