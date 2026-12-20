-- Read only. Development SQL Editor. Compare before, after and after reversal.
WITH hooks AS (
  SELECT e.evtname AS hook, e.evtevent AS phase, e.evtenabled AS mode,
         e.evttags IS NULL OR 'CREATE SCHEMA'=ANY(e.evttags) AS create_tag,
         e.evttags IS NULL OR 'DROP SCHEMA'=ANY(e.evttags) AS drop_tag,
         n.nspname AS fn_schema, p.proname AS fn, p.prosecdef AS definer,
         md5(p.prosrc) AS body_fingerprint
  FROM pg_event_trigger e JOIN pg_proc p ON p.oid=e.evtfoid
  JOIN pg_namespace n ON n.oid=p.pronamespace
), cfg AS (
  SELECT s.setdatabase, s.setrole, v
  FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) u(v)
  WHERE s.setrole IN (0,'authenticator'::regrole::oid)
    AND split_part(v,'=',1)='pgrst.db_schemas'
), target AS (
  SELECT * FROM pg_namespace WHERE nspname='pgrst_no_exposed_schemas'
)
SELECT current_setting('server_version_num')::int AS server_version,
       r.rolsuper AS operator_superuser, r.rolcreaterole AS operator_createrole,
       EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid
               AND roleid='authenticator'::regrole::oid AND admin_option) AS direct_admin_option,
       (SELECT count(*) FROM pg_default_acl WHERE defaclrole=r.oid
          AND defaclobjtype='n') AS custom_schema_defaults,
       (SELECT jsonb_agg(to_jsonb(h) ORDER BY hook) FROM hooks h
          WHERE mode IN ('O','A') AND (create_tag OR drop_tag)) AS review_hooks,
       (SELECT count(*) FROM cfg) AS schema_settings,
       EXISTS (SELECT FROM cfg WHERE setdatabase=0 AND setrole='authenticator'::regrole::oid
               AND v='pgrst.db_schemas=pgrst_no_exposed_schemas') AS expected_override,
       (SELECT oid FROM target) AS target_oid,
       (SELECT nspowner=r.oid FROM target) AS owner_matches,
       (SELECT count(*) FROM target t CROSS JOIN LATERAL
          aclexplode(coalesce(t.nspacl,acldefault('n',t.nspowner))) a
          WHERE a.grantee<>t.nspowner) AS non_owner_grants,
       (SELECT count(*) FROM pg_namespace n
          WHERE n.nspname !~ '^pg_' AND n.nspname<>'pgrst_no_exposed_schemas') AS existing_schemas,
       (SELECT md5(string_agg(md5(n.nspname::text || ':' || n.nspowner::text || ':' ||
          coalesce(n.nspacl::text,'default')),',' ORDER BY n.oid))
          FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname<>'pgrst_no_exposed_schemas')
          AS existing_acl_fingerprint
FROM pg_roles r WHERE r.rolname=current_user;
