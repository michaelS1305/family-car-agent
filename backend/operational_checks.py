"""Optional development startup check. No routes or background work."""
import logging
import os
import re

from psycopg.conninfo import conninfo_to_dict

from environment import resolve_environment


# Same legacy inventory as the pre-analytics checkpoint. Do not derive the
# expected digest from the environment being checked.
_ROLE = """
WITH t AS (SELECT relname,relacl,relrowsecurity FROM pg_class
 WHERE relnamespace='public'::regnamespace AND relname IN
 ('users','families','ad_user_state','chat_requests','native_push_events',
 'native_push_deliveries','native_push_installations','account_deletion_jobs','account_deletion_receipts'))
SELECT current_user='postgres' AND session_user='postgres',
 current_setting('transaction_read_only')='on',
 current_database()='postgres' AND coalesce(to_regnamespace('pgrst_no_exposed_schemas')::oid=%s,false),
 (SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname=current_user),
 has_table_privilege('public.users','UPDATE')
 AND has_table_privilege('public.users','SELECT'),
 (SELECT bool_and(has_table_privilege('public.'||n,'SELECT')) FROM unnest(ARRAY[
 'families','vehicles','ai_budget_policies','ai_provider_calls','vehicle_events','vehicle_driver_sessions']) n),
 (SELECT count(*)=9 AND md5(string_agg(relname||coalesce(relacl::text,'-')||relrowsecurity::text,',' ORDER BY relname))=%s FROM t),
 to_regnamespace('fca_analytics') IS NULL AND NOT EXISTS
 (SELECT FROM pg_attribute WHERE attrelid='public.users'::regclass AND attname='activation_seen' AND NOT attisdropped)
"""


def verify_dev_pool(pool):
    """At most once during each explicitly opted-in application startup."""
    value = os.getenv('FCA_DEV_ROLE_CHECK')
    if not value or os.getenv('FCA_ENVIRONMENT') != 'development':
        return
    checks = (False,) * 8
    try:
        ref, oid, digest = value.split(':')
        opts = conninfo_to_dict(pool.conninfo)
        if (resolve_environment() != 'development' or not re.fullmatch('[a-z]{20}', ref)
                or not re.fullmatch('[0-9a-f]{32}', digest)
                or not re.fullmatch('[0-9]{1,10}', oid)
                or opts.get('user') != 'postgres.'+ref
                or not re.fullmatch(r'[a-z0-9-]+[.]pooler[.]supabase[.]com', opts.get('host',''))
                or opts.get('port','5432') != '5432' or opts.get('dbname') != 'postgres'
                or opts.get('hostaddr') or opts.get('service')):
            raise ValueError()
        with pool.connection(timeout=4) as c, c.transaction():
            c.execute('SET TRANSACTION READ ONLY')
            c.execute("SET LOCAL statement_timeout='3s'")
            c.execute("SET LOCAL lock_timeout='750ms'")
            checks = tuple(x is True for x in c.execute(_ROLE, (int(oid),digest)).fetchone())
    except Exception:
        checks = (False,) * 8
    if len(checks) != 8:
        checks = (False,) * 8
    passed = all(checks)
    logging.getLogger('fca.startup').warning('dev_role checks=%s', checks)
    if not passed:
        raise RuntimeError('Development preflight failed')
