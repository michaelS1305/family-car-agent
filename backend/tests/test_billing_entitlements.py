from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from billing_entitlements import Uncertainty, resolve
from deletion_gate import IdentityUnavailable, lock_identity
from test_billing_schema import BillingFixture


class Entitlements(BillingFixture):
    database = 'fca_entitlement_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.execute('GRANT SELECT ON auth.users,account_deletion_jobs TO service_role')

    def setUp(self):
        self.c.execute('TRUNCATE billing_accounts,account_deletion_jobs CASCADE')
        self.c.execute('UPDATE users SET family_id=10 WHERE id=2')
        self.auth = self.one('SELECT auth_user_id FROM users WHERE id=2')
        self.now = datetime.now(timezone.utc)

    def one(self, sql, *args):
        return self.c.execute(sql, args).fetchone()[0]

    def source(self, family=False, store='app_store', days=1):
        payer = 3 if family else 2
        row = self.c.execute('SELECT id FROM billing_accounts WHERE user_id=%s', (payer,)).fetchone()
        account = row[0] if row else self.one("""INSERT INTO billing_accounts(environment,user_id)
            VALUES('development',%s) RETURNING id""", payer)
        product = self.one('SELECT id FROM billing_products WHERE store=%s AND capacity=%s',
                           store, 3 if family else 1)
        end = self.now + timedelta(days=days)
        sid = self.one("""INSERT INTO billing_subscriptions(environment,store_environment,store,
            billing_account_id,chain_reference,product_id,family_id,ownership_status,access_status,
            renewal_status,access_until,last_verified_at)
            VALUES('development','sandbox',%s,%s,%s,%s,%s,'bound','active','renewing',%s,now())
            RETURNING id""", store, account, str(uuid4()), product, 10 if family else None, end)
        tx = self.one("""INSERT INTO billing_transactions(environment,store_environment,store,
            subscription_id,store_transaction_id,product_id,purchased_at,expires_at,verified_at,transaction_status)
            VALUES('development','sandbox',%s,%s,%s,%s,now()-interval '5 days',%s,now(),'verified')
            RETURNING id""", store, sid, str(uuid4()), product, end)
        if family:
            self.period = self.one("""INSERT INTO billing_periods(subscription_id,period_number,
                starts_at,ends_at,capacity,status,opening_transaction_id)
                VALUES(%s,1,now()-interval '1 day',%s,3,'open',%s) RETURNING id""", sid, end, tx)
            self.c.execute("""INSERT INTO billing_seats(period_id,seat_number,user_id,allocation_order)
                VALUES(%s,1,2,1)""", (self.period,))
        return sid

    def read(self, **kw):
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            return resolve(c, 'development', 2, self.auth, **kw)

    def hint(self, reason, days=1):
        return Uncertainty('development', self.auth, reason, self.now+timedelta(days=days))

    def test_free(self):
        d = self.read()
        self.assertFalse(d.plus_quota or d.suppress_ads or d.pending)
        self.assertIsNone(d.valid_until)
        self.assertEqual(self.one('SELECT count(*) FROM billing_accounts'), 0)

    def test_personal_cancel(self):
        self.source()
        self.c.execute("UPDATE billing_subscriptions SET renewal_status='cancelled'")
        self.assertTrue(self.read().plus)
        self.assertEqual(self.read().grants[0].plan, 'personal')

    def test_exact_end(self):
        # Freeze only the SQL clock. Execute the real query and policy at equality.
        import billing_entitlements as module
        from unittest.mock import patch
        self.source()
        end = self.now + timedelta(days=1)
        stamp = end.isoformat()
        fixed = module._READ.replace("statement_timestamp()", f"TIMESTAMPTZ '{stamp}'")
        with patch.object(module, '_READ', fixed):
            d = self.read(uncertainty=Uncertainty('development', self.auth, 'temporary', end))
            self.assertEqual(d.as_of, end)
            self.assertFalse(d.plus or d.suppress_ads)

    def test_wrong_period_receipt(self):
        self.source()
        self.c.execute("UPDATE billing_transactions SET expires_at=expires_at-interval '1 hour'")
        self.assertFalse(self.read().plus)

    def test_expired_without_worker(self):
        self.source(days=0)
        self.assertFalse(self.read().plus)

    def test_grace(self):
        self.source(days=-1)
        self.c.execute("UPDATE billing_subscriptions SET access_status='grace',grace_until=now()+interval '1 day'")
        self.assertTrue(self.read().grants[0].grace)
        self.c.execute('UPDATE billing_subscriptions SET grace_until=now()')
        self.assertFalse(self.read().plus)

    def test_terminal_and_pending(self):
        self.source()
        for status in ('expired','suspended','revoked','pending'):
            self.c.execute('UPDATE billing_subscriptions SET access_status=%s', (status,))
            d = self.read()
            self.assertFalse(d.plus_quota or d.suppress_ads)
            self.assertEqual(d.pending, status == 'pending')

    def test_temporary(self):
        for reason in ('temporary','provider_unavailable','reconciling'):
            d = self.read(uncertainty=self.hint(reason))
            self.assertTrue(d.suppress_ads)
            self.assertFalse(d.plus_quota)
            self.assertFalse(self.read(uncertainty=self.hint(reason,0)).suppress_ads)

    def test_outage(self):
        self.source()
        d = self.read(uncertainty=self.hint('provider_unavailable',3))
        self.assertTrue(d.plus_quota and d.suppress_ads)
        self.assertLess(d.valid_until, d.hold_until)

    def test_scope(self):
        with self.assertRaises(ValueError):
            self.read(uncertainty=Uncertainty('development',uuid4(),'temporary',self.now))
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            for env, auth in [('production',self.auth), ('development',uuid4())]:
                with self.assertRaises(IdentityUnavailable):
                    resolve(c, env, 2, auth)

    def test_multiple(self):
        a = self.source()
        self.source(store='play_store', days=2)
        self.source(family=True)
        d = self.read()
        self.assertEqual(len(d.grants), 3)
        self.assertIs(d.plus_quota, True)
        self.assertEqual(d.valid_until, self.now+timedelta(days=2))
        self.c.execute("UPDATE billing_subscriptions SET access_status='expired' WHERE id=%s", (a,))
        self.assertEqual(len(self.read().grants), 2)

    def test_no_implicit_family_grant(self):
        self.source(family=True)
        for user in (1,3,5):
            auth = self.one('SELECT auth_user_id FROM users WHERE id=%s', user)
            with self.pg.connect(self.dsn) as c:
                c.execute('SET LOCAL ROLE service_role')
                self.assertFalse(resolve(c,'development',user,auth).plus)

    def test_membership_and_slot(self):
        self.source(family=True)
        self.assertEqual(self.read().grants[0].seat_number,1)
        self.c.execute('UPDATE users SET family_id=20 WHERE id=2')
        self.assertFalse(self.read().plus)
        self.c.execute("UPDATE billing_seats SET status='member_left',detached_at=now()")
        self.c.execute('UPDATE users SET family_id=10 WHERE id=2')
        self.assertFalse(self.read().plus)
        self.c.execute("UPDATE billing_seats SET status='assigned',detached_at=NULL")
        self.assertTrue(self.read().plus)
        self.c.execute("UPDATE billing_periods SET status='closed'")
        self.assertFalse(self.read().plus)

    def test_family_grace_with_valid_seat(self):
        self.source(family=True, days=2)
        paid_end = self.now - timedelta(hours=1)
        grace_end = self.now + timedelta(hours=1)
        self.c.execute("UPDATE billing_transactions SET expires_at=%s", (paid_end,))
        self.c.execute("""UPDATE billing_subscriptions SET access_status='grace',
                       access_until=%s, grace_until=%s""", (paid_end, grace_end))
        self.assertEqual(self.read().valid_until, grace_end)
        self.c.execute("UPDATE billing_periods SET ends_at=now()")
        self.assertFalse(self.read().plus)

    def test_outage_after_expiry(self):
        self.source(days=0)
        d = self.read(uncertainty=self.hint('provider_unavailable'))
        self.assertTrue(d.suppress_ads)
        self.assertFalse(d.plus_quota)

    def test_period_limit(self):
        self.source(family=True)
        self.c.execute("UPDATE billing_periods SET ends_at=now()")
        self.assertFalse(self.read().plus)

    def test_deleted_payer(self):
        self.source(family=True)
        with self.c.transaction() as t:
            self.c.execute('DELETE FROM users WHERE id=3')
            self.assertTrue(resolve(self.c,'development',2,self.auth).plus)
            raise self.pg.Rollback(t)

    def test_revoked_evidence(self):
        self.source()
        self.c.execute("UPDATE billing_transactions SET transaction_status='revoked',revoked_at=now(),verified_at=now()")
        self.assertFalse(self.read().plus)

    def test_ownership(self):
        self.source()
        for owner in ('unassigned','review','duplicate','orphaned'):
            self.c.execute('UPDATE billing_subscriptions SET ownership_status=%s',(owner,))
            self.assertFalse(self.read().plus)

    def test_concurrent_revocation(self):
        self.source()
        with self.pg.connect(self.dsn) as writer:
            writer.execute("UPDATE billing_subscriptions SET access_status='revoked'")
            self.assertTrue(self.read().plus)
        self.assertFalse(self.read().plus)

    def test_concurrent_deletion(self):
        from time import monotonic
        with ThreadPoolExecutor(1) as pool:
            with self.pg.connect(self.dsn) as writer:
                lock_identity(writer,self.auth,exclusive=True)
                future = pool.submit(self.read)
                deadline = monotonic()+3
                while not writer.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
                    AND NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
                    self.assertLess(monotonic(), deadline)
                writer.execute('INSERT INTO account_deletion_jobs VALUES(%s)',(self.auth,))
            with self.assertRaises(IdentityUnavailable):
                future.result(timeout=5)

    def test_query_count(self):
        self.source()
        self.source(family=True)
        queries = []
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            class Counter:
                info = c.info
                def execute(self, sql, args):
                    queries.append(sql)
                    return c.execute(sql,args)
            self.assertTrue(resolve(Counter(),'development',2,self.auth).plus)
        self.assertEqual(len(queries),2)
        self.assertIn('pg_advisory_xact_lock_shared',queries[0])
        self.assertIn('statement_timestamp()',queries[1])
