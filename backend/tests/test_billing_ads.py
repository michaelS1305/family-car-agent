"""Real PostgreSQL, synthetic policies only. No ad or billing provider."""
import os
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from psycopg_pool import ConnectionPool

import chat_ads as ads
import test_billing_entitlements as ent
from test_billing_schema import BillingFixture


class BillingAds(BillingFixture):
    database = 'fca_ads_billing_synthetic'
    one = ent.Entitlements.one
    source = ent.Entitlements.source

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.execute('GRANT SELECT ON auth.users,account_deletion_jobs TO service_role')
        cls.c.execute("DELETE FROM ad_user_state; DELETE FROM ad_policies WHERE environment='development'")
        cls.c.execute("""INSERT INTO ad_policies(environment,mode,frequency)
                         VALUES('development','test',1)""")
        cls.pool = ConnectionPool(cls.dsn, min_size=2, max_size=4, open=True,
            kwargs={'options':'-c role=service_role','prepare_threshold':None})
        cls.addClassCleanup(cls.pool.close)
        cls.pool.wait()

    def setUp(self):
        self.enterContext(patch.dict(os.environ, FCA_BILLING_ADS_ENABLED='1', FCA_ENVIRONMENT='development'))
        ent.Entitlements.setUp(self)
        self.c.execute('TRUNCATE chat_requests,ad_user_state')
        self.user = SimpleNamespace(user_id=2, family_id=10)
        self.now = self.one('SELECT clock_timestamp()')

    def start(self, response='{}'):
        return self.c.execute("""INSERT INTO chat_requests(user_id,family_id,final_response)
            VALUES(2,10,%s::jsonb) RETURNING id,request_id""",(response,)).fetchone()

    def finish(self, pair=None):
        rid,key = pair or self.start()
        with self.pool.connection() as conn:
            ads.stamp_completed(conn, self.user, rid)
        return key

    def sync(self):
        ads.synchronize(self.pool, self.user)

    def claim(self,key):
        return ads.claim(self.pool,self.user,key,self.now)['status']

    def allowed(self):
        return ads.policy_status(self.pool,self.user)['ads_allowed']

    def test_idle_round_trip_and_retry(self):
        old = self.finish()
        self.sync()
        pending = self.finish()
        processing = self.start()
        self.source()
        self.c.execute("UPDATE billing_subscriptions SET access_status='revoked'")
        self.assertTrue(self.allowed())
        self.assertEqual(self.claim(old),'not_due')
        self.assertEqual(self.claim(pending),'not_due')
        self.assertEqual(self.claim(self.finish(processing)),'not_due')
        self.assertEqual(self.one("SELECT completed_count FROM ad_user_state"),2)
        new = self.finish()
        self.assertEqual(self.claim(new),'granted')
        self.assertEqual(self.claim(new),'already_consumed')

    def test_idle_sync_preserves_row_and_claim_still_rechecks(self):
        key = self.finish()
        self.sync()
        state = "SELECT xmin,completed_count,cycle_count FROM ad_user_state WHERE user_id=2"
        before = self.c.execute(state).fetchone()
        self.assertEqual(before[1:], (1, 0))
        with patch.object(ads.billing, 'ad_boundary', wraps=ads.billing.ad_boundary) as boundary:
            self.sync()
            self.assertEqual(boundary.call_count, 1)
            self.assertEqual(self.c.execute(state).fetchone(), before)
            self.source()
            self.assertEqual(self.claim(key), 'disabled')
            self.assertEqual(boundary.call_count, 2)
        self.assertEqual(self.one('SELECT count(*) FROM chat_requests WHERE ad_claimed_at IS NOT NULL'), 0)

    def test_claim_after_idle_sync_uses_current_nonzero_epoch(self):
        self.sync()
        self.c.execute("UPDATE ad_user_state SET ad_epoch=ad_epoch+1")
        key = self.finish()
        self.sync()
        self.assertGreater(self.one('SELECT ad_epoch FROM chat_requests'), 0)
        self.assertEqual(self.claim(key), 'granted')
        self.assertEqual(self.claim(key), 'already_consumed')

    def test_empty_sync_applies_epoch_and_policy_changes_independently(self):
        self.sync()
        version = self.one('SELECT policy_version FROM ad_user_state')
        for change in ('ad_epoch=ad_epoch+1', 'policy_version=policy_version+1'):
            self.c.execute('UPDATE ad_user_state SET completed_count=9,cycle_count=1,' + change)
            self.sync()
            self.assertEqual(self.c.execute("""SELECT completed_count,cycle_count,policy_version,
                ad_cycle_epoch=ad_epoch FROM ad_user_state""").fetchone(), (9, 0, version, True))

    def test_cycle_and_lifetime(self):
        self.c.execute("""INSERT INTO ad_user_state(environment,user_id,policy_version,completed_count,cycle_count)
                          VALUES('development',2,1,9,1)""")
        self.source()
        self.c.execute("UPDATE billing_subscriptions SET access_status='revoked'")
        with patch.dict(os.environ,FCA_BILLING_ADS_ENABLED='0'):
            self.sync()
            self.assertEqual(self.c.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(9,1))
        self.sync()
        self.assertEqual(self.c.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(9,0))

    def test_family_idle_change(self):
        key = self.finish()
        self.sync()
        self.source(True)
        self.assertFalse(self.allowed())
        self.c.execute("UPDATE billing_seats SET status='member_left',detached_at=now()")
        self.assertEqual(self.claim(key),'not_due')
        self.assertTrue(self.allowed())

    def test_manual_epoch_boundary(self):
        old = self.finish()
        self.sync()
        pending = self.finish()
        self.c.execute("UPDATE ad_user_state SET ad_epoch=ad_epoch+1")
        self.assertEqual(self.claim(old),'not_due')
        self.assertEqual(self.claim(pending),'not_due')
        self.assertEqual(self.one("SELECT count(ad_opportunity_id) FROM chat_requests"),1)
        self.assertEqual(self.claim(self.finish()),'granted')

    def test_overlap_and_refund(self):
        self.assertTrue(self.allowed())
        self.source()
        self.source(True,'play_store')
        self.assertFalse(self.allowed())
        self.c.execute("UPDATE billing_transactions SET transaction_status='refunded' WHERE store='app_store'")
        self.assertFalse(self.allowed())
        self.assertEqual(self.claim(self.finish()),'disabled')
        self.c.execute("UPDATE billing_seats SET status='member_left',detached_at=now()")
        self.assertTrue(self.allowed())
        self.assertEqual(self.claim(self.finish()),'granted')

    def test_grace_clock_and_crossing(self):
        self.source(days=-1)
        self.assertTrue(self.allowed())
        end = self.one("""UPDATE billing_subscriptions SET access_status='grace',
            grace_until=now()+interval '1 second' RETURNING grace_until""")
        self.assertFalse(self.allowed())
        started = self.start()
        self.finish()
        self.assertEqual(self.one("SELECT count(*) FROM chat_requests WHERE ad_environment IS NOT NULL"),0)
        self.c.execute("SELECT pg_sleep(greatest(0,extract(epoch FROM (%s-clock_timestamp()))))",(end,))
        self.assertTrue(self.allowed())
        self.assertEqual(self.claim(self.finish(started)), 'not_due')
        self.assertEqual(self.claim(self.finish()), 'granted')

    def test_bounded_uncertainty(self):
        key = self.finish()
        self.sync()
        for reason in ('temporary','provider_unavailable','reconciling'):
            hint = ads.billing.Uncertainty('development',self.auth,reason,
                self.one("SELECT clock_timestamp()+interval '1 second'"))
            with self.pool.connection() as conn:
                ads.record_hold(conn,2,hint)
            self.assertEqual(self.claim(key),'disabled')
            self.assertFalse(self.allowed())
        with self.pool.connection() as conn:
            ads.record_hold(conn,2,hint)
        self.assertEqual(self.one("SELECT ad_hold_until FROM ad_user_state"),hint.until)
        self.c.execute("SELECT pg_sleep(greatest(0,extract(epoch FROM (%s-clock_timestamp()))))",(hint.until,))
        self.assertTrue(self.allowed())
        self.assertEqual(self.claim(key),'not_due')
        self.assertEqual(self.claim(self.finish()),'granted')

    def test_action_and_recovery(self):
        for response in ('{"action_result":true}', '{"recovery_receipt":true}'):
            self.assertEqual(self.claim(self.finish(self.start(response))),'not_due')
        self.assertEqual(self.one('SELECT completed_count FROM ad_user_state'),0)

    def test_overlap_during_claim_and_retry(self):
        key = self.finish()
        self.sync()
        self.source()
        self.assertEqual(self.claim(key),'disabled')
        self.source(store='play_store')
        self.c.execute("UPDATE billing_subscriptions SET access_status='suspended' WHERE store='app_store'")
        self.assertFalse(self.allowed())
        self.c.execute("UPDATE billing_subscriptions SET access_status='revoked' WHERE store='play_store'")
        self.assertEqual(self.claim(key),'not_due')
        self.assertEqual(self.claim(self.finish()),'granted')
        self.assertEqual(self.one("SELECT completed_count FROM ad_user_state"),2)

    def test_hold_crosses_request_and_cannot_leak(self):
        pair = self.start()
        until = self.one("SELECT clock_timestamp()+interval '1 second'")
        hint = ads.billing.Uncertainty('development',self.auth,'temporary',until)
        with self.pool.connection() as conn:
            with self.assertRaises(ValueError):
                ads.record_hold(conn,3,hint)
            ads.record_hold(conn,2,hint)
        self.assertTrue(ads.policy_status(self.pool,SimpleNamespace(user_id=3,family_id=10))['ads_allowed'])
        self.c.execute("SELECT pg_sleep(greatest(0,extract(epoch FROM (%s-clock_timestamp()))))",(until,))
        self.assertEqual(self.claim(self.finish(pair)),'not_due')
        self.assertEqual(self.claim(self.finish()),'granted')

    def test_sql_failure_preserves_answer(self):
        key = self.finish()
        self.sync()
        self.c.execute('REVOKE SELECT ON billing_subscriptions FROM service_role')
        try:
            with self.assertLogs('fca.chat.ads'):
                self.assertEqual(self.claim(key),'unavailable')
                self.assertEqual(ads.policy_status(self.pool,self.user)['status'],'unavailable')
                pair = self.start()
                with self.pool.connection() as conn, conn.transaction():
                    auth = ads.require_user(conn,2)
                    conn.execute("UPDATE chat_requests SET final_response='{}' WHERE id=%s",(pair[0],))
                    ads.stamp_completed(conn,self.user,pair[0],auth_id=auth)
                    self.assertEqual(conn.execute("SELECT 1").fetchone(),(1,))
            self.assertEqual(self.c.execute("SELECT status,ad_environment FROM chat_requests WHERE id=%s",
                                           (pair[0],)).fetchone(),('completed',None))
            self.assertEqual(self.one('SELECT count(ad_claimed_at) FROM chat_requests'),0)
        finally:
            self.c.execute('GRANT SELECT ON billing_subscriptions TO service_role')

    def test_upgrade_between_stamp_and_sync(self):
        key = self.finish()
        self.source()
        self.sync()
        self.assertEqual(self.claim(key),'disabled')
        self.assertEqual(self.one('SELECT count(ad_opportunity_id) FROM chat_requests'),0)

    def race(self, writer, key, outcome):
        with ThreadPoolExecutor(1) as executor:
            with self.c.transaction():
                writer()
                attempt = executor.submit(self.claim,key)
                end = monotonic()+0.2
                while not self.one("""SELECT EXISTS(SELECT FROM pg_stat_activity
                        WHERE pg_backend_pid()=ANY(pg_blocking_pids(pid)))"""):
                    self.assertLess(monotonic(),end,'claim never blocked behind billing')
            self.assertEqual(attempt.result(),outcome)

    def test_concurrent_upgrade(self):
        key = self.finish()
        self.sync()
        self.race(self.source,key,'disabled')
        self.assertEqual(self.one('SELECT count(ad_claimed_at) FROM chat_requests'),0)

    def test_concurrent_revocation(self):
        key = self.finish()
        self.sync()
        self.source()
        self.race(lambda:self.c.execute("UPDATE billing_subscriptions SET access_status='revoked'"),
                  key,'not_due')
        self.assertTrue(self.allowed())
        self.assertEqual(self.claim(self.finish()),'granted')
