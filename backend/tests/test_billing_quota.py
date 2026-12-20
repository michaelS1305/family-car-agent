"""Disposable PostgreSQL only. All limits here are synthetic boundary values."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
import sys
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch


import ai_budget
import ai_capacity
import ai_consent
import test_billing_entitlements as ent
from test_billing_schema import BillingFixture, ROOT
from deletion_gate import IdentityUnavailable


class PlusQuota(BillingFixture):
    database = 'fca_quota_synthetic'
    source = ent.Entitlements.source
    one = ent.Entitlements.one

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from psycopg_pool import ConnectionPool
        from test_database_atomic_creation import load_database_module_without_real_connection
        cls.database_module = load_database_module_without_real_connection()
        cls.setup_budget()
        cls.c.execute((ROOT/'2026121802_billing_lifecycle.sql').read_text(encoding='utf8'))
        cls.pool=ConnectionPool(cls.dsn, min_size=2, max_size=4, open=True,
                                kwargs={'options':'-c role=service_role','prepare_threshold':None})
        cls.addClassCleanup(cls.pool.close)

    @classmethod
    def setup_budget(cls):
        cls.c.execute("""ALTER TABLE chat_requests ADD COLUMN lease_token uuid,
                       ADD COLUMN lease_expires_at timestamptz;
            GRANT SELECT ON auth.users,account_deletion_jobs TO service_role;
            CREATE TABLE gemini_capacity_policies(capacity_pool text PRIMARY KEY,max_concurrency integer,
              updated_at timestamptz DEFAULT now());
            INSERT INTO gemini_capacity_policies VALUES('gemini-default',50,now());
            CREATE TABLE gemini_call_permits(permit_id uuid PRIMARY KEY,chat_request_id bigint UNIQUE
              REFERENCES chat_requests,attempt_token uuid,capacity_pool text REFERENCES gemini_capacity_policies,
              acquired_at timestamptz,expires_at timestamptz);
            CREATE INDEX gemini_call_permits_pool_expiry_idx ON gemini_call_permits(capacity_pool,expires_at)""")
        for name in ('2026120301_ai_provider_budget.sql','2026120901_ai_consent.sql'):
            cls.c.execute((ROOT/name).read_text(encoding='utf8'))

    def setUp(self):
        env=patch.dict(os.environ,FCA_BILLING_QUOTAS_ENABLED='1',FCA_ENVIRONMENT='development')
        env.start()
        self.addCleanup(env.stop)
        self.c.execute("""TRUNCATE billing_accounts,ai_budget_policies,ai_call_permits,
                          ai_consents,account_deletion_jobs CASCADE;
            INSERT INTO ai_budget_policies VALUES('development',true,10000,1,2,now());
            UPDATE billing_plus_limits SET enabled=true,daily_messages=3,monthly_messages=4;
            UPDATE users SET family_id=10 WHERE id=2""")
        self.c.execute("INSERT INTO ai_consents SELECT id,'granted',%s,1,now() FROM auth.users",
                       (ai_consent.VERSION,))
        self.auth=self.one("SELECT auth_user_id FROM users WHERE id=2")
        self.now=datetime.now(timezone.utc)

    def request(self,user=2):
        return self.c.execute("""INSERT INTO chat_requests(user_id,family_id,status,lease_token,lease_expires_at)
            VALUES(%s,10,'processing',gen_random_uuid(),now()+interval '5 minutes')
            RETURNING id,lease_token""",(user,)).fetchone()

    def admit(self,user=2,request=None,amount=1):
        rid,token=request or self.request(user)
        return ai_capacity.acquire(self.pool,rid,token,'development',amount)[0]

    def display(self):
        # Use the actual reservation-family lock helper with the local DB pool.
        with patch.dict(sys.modules, database=self.database_module):
            return ai_budget.quota_status(self.pool,SimpleNamespace(user_id=2,family_id=10,auth_user_id=self.auth))

    def denied(self,code='AI_USER_QUOTA_EXCEEDED'):
        before=self.one('SELECT count(*) FROM ai_provider_calls')
        with self.assertRaises(ai_budget.BudgetUnavailable) as error:
            self.admit()
        self.assertEqual(error.exception.code,code)
        self.assertEqual(self.one('SELECT count(*) FROM ai_provider_calls'),before)

    def test_owner_change_after_identity_gate_rejects_free_reservation(self):
        self._reject_owner_change()

    def test_owner_change_with_billing_disabled(self):
        with patch.dict(os.environ, FCA_BILLING_QUOTAS_ENABLED='0'):
            self._reject_owner_change()

    def _reject_owner_change(self):
        gate = ai_capacity.require_request
        self.assertEqual(self.c.execute("""UPDATE ai_consents SET state='revoked'
            WHERE auth_user_id=(SELECT auth_user_id FROM users WHERE id=3)""").rowcount, 1)

        def reassign(conn, rid):
            principal = gate(conn, rid)
            self.assertEqual(principal, (2, self.auth))
            # Commit on the independent fixture connection before the attempt lock.
            self.assertNotEqual(conn.info.backend_pid, self.c.info.backend_pid)
            self.assertEqual(self.c.execute(
                'UPDATE chat_requests SET user_id=3 WHERE id=%s AND user_id=2', (rid,)
            ).rowcount, 1)
            return principal

        req = self.request()
        with patch.object(ai_capacity, 'require_request', reassign):
            with self.assertRaises(ai_budget.BudgetUnavailable) as error:
                self.admit(request=req)
        self.assertEqual(error.exception.code, 'AI_ATTEMPT_UNAVAILABLE')
        self.assertEqual(self.one('SELECT user_id FROM chat_requests WHERE id=%s', req[0]), 3)
        self.assertEqual(self.one('SELECT count(*) FROM ai_provider_calls'), 0)
        self.assertEqual(self.one('SELECT count(*) FROM ai_call_permits'), 0)

    def test_free_upgrade_downgrade_retry(self):
        req=self.request()
        self.admit(request=req)
        self.denied()
        self.source()
        status=self.display()
        self.assertEqual(set(status),{'server_time','daily','monthly'})
        self.assertEqual(set(status['daily']),{'remaining_percentage','reset_at','exhausted'})
        self.assertEqual(status['daily']['remaining_percentage'],66)
        self.admit()
        self.c.execute("UPDATE billing_subscriptions SET access_status='expired'")
        self.assertTrue(self.display()['daily']['exhausted'])
        self.denied()
        self.c.execute('DELETE FROM ai_call_permits WHERE chat_request_id=%s',(req[0],))
        retry=self.c.execute("""UPDATE chat_requests SET lease_token=gen_random_uuid()
                WHERE id=%s RETURNING id,lease_token""",(req[0],)).fetchone()
        self.admit(request=retry)
        self.assertEqual(self.one('SELECT count(DISTINCT chat_request_id) FROM ai_provider_calls'),2)
        self.assertEqual(self.one('SELECT sum(reserved_nano) FROM ai_provider_calls'),3)

    def test_dynamic_and_overlap(self):
        self.source()
        self.source(store='play_store')
        self.source(family=True)
        for _ in range(3):
            self.admit()
        self.denied()
        self.c.execute('UPDATE billing_plus_limits SET daily_messages=5')
        self.admit()
        self.denied()
        self.assertTrue(self.display()['monthly']['exhausted'])
        self.assertEqual(self.display()['daily']['remaining_percentage'],20)
        self.c.execute('UPDATE billing_plus_limits SET enabled=false')
        self.assertTrue(self.display()['daily']['exhausted'])
        self.denied()

    def test_family_is_individual(self):
        self.source(family=True)
        self.c.execute('INSERT INTO billing_seats(period_id,seat_number,user_id,allocation_order) VALUES(%s,2,4,2)',
                       (self.period,))
        for _ in range(3):
            self.admit()
        self.denied()
        self.admit(4)
        self.admit(4)
        self.admit(3)
        with self.assertRaises(ai_budget.BudgetUnavailable):
            self.admit(3)
        self.c.execute('UPDATE users SET family_id=20 WHERE id=2')
        self.c.execute('UPDATE billing_plus_limits SET daily_messages=5')
        self.denied()

    def test_departure_during_plus_reservation(self):
        self.source(family=True)
        self.admit()
        request = self.request()
        with self.c.transaction():
            self.c.execute('UPDATE users SET family_id=20 WHERE id=2')
            with ThreadPoolExecutor(1) as worker:
                with self.assertRaises(ai_budget.BudgetUnavailable) as error:
                    worker.submit(self.admit,2,request).result(timeout=4)
                self.assertEqual(error.exception.code,'AI_POLICY_UNAVAILABLE')
                self.assertIsInstance(error.exception.__cause__,self.pg.errors.LockNotAvailable)
        self.assertEqual(self.one("SELECT count(*) FROM ai_provider_calls"),1)
        self.denied()
        self.c.execute('UPDATE users SET family_id=10 WHERE id=2')
        self.admit()
        self.assertEqual(self.one("SELECT count(*) FROM ai_provider_calls"),2)

    def test_grace_and_budget(self):
        self.source(days=-1)
        self.admit()
        self.denied()
        self.c.execute("UPDATE billing_subscriptions SET access_status='grace',grace_until=now()+interval '1 hour'")
        self.admit()
        self.c.execute('UPDATE ai_budget_policies SET monthly_budget_nano=2')
        self.denied('AI_BUDGET_EXHAUSTED')
        self.c.execute("UPDATE billing_subscriptions SET grace_until=now()")
        self.assertTrue(self.display()['daily']['exhausted'])

    def test_no_unverified_boost(self):
        self.admit()
        self.source()
        for status in ('pending','suspended','expired','revoked'):
            self.c.execute('UPDATE billing_subscriptions SET access_status=%s',(status,))
            self.denied()
        self.c.execute("""UPDATE billing_subscriptions SET access_status='active';
                          UPDATE billing_transactions SET transaction_status='refunded'""")
        self.denied()
        self.assertTrue(self.display()['daily']['exhausted'])

    def test_revoked_consent_and_identity(self):
        self.source()
        self.admit()
        self.c.execute("UPDATE ai_consents SET state='revoked'")
        with self.assertRaises(ai_consent.ConsentRequired):
            self.admit()
        self.c.execute('INSERT INTO account_deletion_jobs VALUES(%s)',(self.auth,))
        with self.assertRaises(IdentityUnavailable):
            self.admit()
        self.assertEqual(self.one('SELECT count(*) FROM ai_provider_calls'),1)

    def test_off_has_no_billing_dependency(self):
        os.environ.pop('FCA_BILLING_QUOTAS_ENABLED')
        self.c.execute('ALTER TABLE billing_plus_limits RENAME TO unavailable_policy')
        try:
            self.admit()
            self.denied()
            self.assertTrue(self.display()['daily']['exhausted'])
        finally:
            self.c.execute('ALTER TABLE unavailable_policy RENAME TO billing_plus_limits')

    def test_last_message(self):
        self.source()
        self.admit()
        self.admit()
        requests=[self.request(),self.request()]
        with ThreadPoolExecutor(2) as pool:
            with self.pg.connect(self.dsn) as writer:
                writer.execute('SELECT * FROM ai_budget_policies FOR UPDATE')
                futures=[pool.submit(self.admit,request=r) for r in requests]
                deadline=monotonic()+4
                while self.one("""SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
                        AND starts_with(query,'SELECT enabled,monthly_budget_nano')
                        AND cardinality(pg_blocking_pids(pid))>0""")<2:
                    self.assertLess(monotonic(),deadline)
            errors=[f.exception(timeout=6) for f in futures]
        self.assertEqual(errors.count(None),1)
        self.assertEqual(next(e for e in errors if e).code,'AI_USER_QUOTA_EXCEEDED')
        self.assertEqual(self.one('SELECT count(*) FROM ai_provider_calls'),3)

    def test_month_after_daily_reset(self):
        self.source()
        self.admit()
        self.admit()
        # Previous days in the same synthetic quota month. The production
        # counter scopes day and month independently.
        self.c.execute("UPDATE ai_provider_calls SET quota_day=quota_day-1")
        self.c.execute("UPDATE billing_subscriptions SET access_status='expired'")
        status=self.display()
        self.assertFalse(status['daily']['exhausted'])
        self.assertTrue(status['monthly']['exhausted'])
        self.denied()
        self.c.execute("""UPDATE ai_provider_calls SET quota_month=(quota_month-interval '1 month')::date,
                          quota_day=(quota_month-interval '1 month')::date""")
        self.admit()

    def test_expiry_between_fence_and_insert(self):
        import billing_entitlements as billing
        self.source()
        self.admit()
        original=billing.fence_quota_sources
        def end_before_write(conn,*args):
            original(conn,*args)
            # Keep both bounds equal and wait for real database time to cross them.
            conn.execute("""UPDATE billing_subscriptions SET access_until=clock_timestamp()+interval '30 ms';
                            UPDATE billing_transactions SET expires_at=(SELECT access_until FROM billing_subscriptions);
                            SELECT pg_sleep(0.05)""")
        with patch.object(billing,'fence_quota_sources',end_before_write):
            self.denied()

    def test_temporary_signal_cannot_change_quota(self):
        from billing_entitlements import resolve, Uncertainty
        from datetime import timedelta
        self.admit()
        with self.pool.connection() as c:
            c.execute('SELECT 1')
            result=resolve(c,'development',2,self.auth,uncertainty=Uncertainty(
                'development',self.auth,'temporary',self.now+timedelta(hours=1)))
            self.assertTrue(result.suppress_ads)
            self.assertFalse(result.plus_quota)
        self.denied()

    def test_read_failure_is_not_an_allowance(self):
        self.source()
        self.admit()
        self.c.execute('ALTER TABLE billing_plus_limits RENAME TO unavailable_policy')
        try:
            self.denied('AI_POLICY_UNAVAILABLE')
            with self.assertRaises(ai_budget.BudgetUnavailable):
                self.display()
        finally:
            self.c.execute('ALTER TABLE unavailable_policy RENAME TO billing_plus_limits')

    def test_display_requires_base_policy_even_with_verified_plus(self):
        self.source()
        self.c.execute("DELETE FROM ai_budget_policies WHERE environment='development'")
        with self.assertRaises(ai_budget.BudgetUnavailable) as error:
            self.display()
        self.assertEqual(error.exception.code, 'AI_POLICY_UNAVAILABLE')

    def test_display_reads_policy_and_grants_together_in_repeatable_snapshot(self):
        import agent_proposals
        self.source()
        self.admit()
        scope = agent_proposals.scope
        execute = self.pg.Connection.execute
        reads = []

        def observe(conn, query, *args, **kwargs):
            if conn is not self.c and isinstance(query, str) and (
                    'ai_budget_policies' in query or 'billing_plus_limits' in query):
                reads.append(query)
            return execute(conn, query, *args, **kwargs)

        def revoke(conn, user):
            result = scope(conn, user)
            self.assertEqual(conn.execute('SHOW transaction_isolation').fetchone()[0], 'repeatable read')
            self.assertNotEqual(conn.info.backend_pid, self.c.info.backend_pid)
            self.c.execute("UPDATE billing_subscriptions SET access_status='revoked'")
            return result

        with patch.object(agent_proposals, 'scope', revoke), patch.object(self.pg.Connection, 'execute', observe):
            snapshot = self.display()
        self.assertEqual(len(reads), 1)
        self.assertIn('ai_budget_policies', reads[0])
        self.assertIn('billing_plus_limits', reads[0])
        self.assertEqual(snapshot['daily']['remaining_percentage'], 66)
        self.assertEqual(snapshot['monthly']['remaining_percentage'], 75)
        self.assertTrue(self.display()['daily']['exhausted'])
        self.c.execute("UPDATE ai_budget_policies SET daily_messages=2,monthly_messages=4")
        self.assertEqual(self.display()['daily']['remaining_percentage'], 50)

    def test_database_disabled(self):
        self.source()
        self.c.execute("UPDATE billing_plus_limits SET enabled=false")
        self.admit()
        self.denied()
        self.assertTrue(self.display()['daily']['exhausted'])

    def test_inflight_revocation(self):
        self.source()
        self.admit()
        with self.pg.connect(self.dsn) as writer:
            writer.execute("UPDATE billing_subscriptions SET access_status='revoked'")
            with self.assertRaises(ai_budget.BudgetUnavailable) as error:
                self.admit()
            self.assertEqual(error.exception.code,'AI_POLICY_UNAVAILABLE')
            self.assertIsInstance(error.exception.__cause__, self.pg.errors.LockNotAvailable)
        self.denied()
