"""Business journeys through the real ledger, migration, identity gate and resolver."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

from billing_entitlements import resolve
from billing_ledger import Ledger, Source, Purchase, Snapshot, Conflict
from test_billing_schema import BillingFixture


class Journeys(BillingFixture):
    database = 'fca_journey_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.execute('GRANT SELECT ON auth.users,account_deletion_jobs TO service_role')

    @contextmanager
    def session(self):
        with self.pg.connect(self.dsn) as c:
            c.execute("SET LOCAL ROLE service_role")
            c.execute("SET LOCAL lock_timeout='5s'")
            yield Ledger(c, 'development')

    def setUp(self):
        self.c.execute("TRUNCATE billing_accounts CASCADE")
        self.c.execute("INSERT INTO users(id,family_id) VALUES(7,10) ON CONFLICT DO NOTHING")
        self.c.execute("INSERT INTO auth.users SELECT auth_user_id FROM users ON CONFLICT DO NOTHING")
        self.auth = dict(self.c.execute('SELECT id,auth_user_id FROM users'))
        with self.session() as l:
            self.payer = l.identity(7, self.auth[7], create=True)
        self.now = datetime.now(timezone.utc)-timedelta(minutes=10)
        self.end = self.now+timedelta(days=1)

    def read(self, user=7):
        with self.session() as l:
            return resolve(l.conn,'development',user,self.auth[user])

    def buy(self, capacity=1, store='app_store', end=None):
        key = Source('sandbox',store,str(uuid4()),self.payer)
        product = self.c.execute("SELECT id FROM billing_products WHERE capacity=%s AND store=%s",
                                 (capacity,store)).fetchone()[0]
        p = Purchase(str(uuid4()), product, self.now, end or self.end, self.now)
        with self.session() as l:
            tx = l.record(key,p)
            state = l.apply(key,l.state(key).version,Snapshot(product,'active','renewing',p.expires_at,self.now))
            # Future authorization workflow is outside this test. Seed only its binding.
            l.conn.execute("""UPDATE billing_subscriptions SET ownership_status='bound',family_id=%s
                              WHERE id=%s""",(10 if capacity>1 else None,state.subscription_id))
        return key,p,tx,state.subscription_id

    def family(self):
        key,p,tx,sid = self.buy(3)
        with self.session() as l:
            period = l.conn.execute("""INSERT INTO billing_periods(subscription_id,period_number,
              starts_at,ends_at,capacity,status,opening_transaction_id)
              VALUES(%s,1,%s,%s,3,'open',%s) RETURNING id""",(sid,self.now,self.end,tx)).fetchone()[0]
            self.seat(l,period,1,2)
        return key,p,period

    def seat(self,l,period,slot,user):
        l.conn.execute("""INSERT INTO billing_seats(period_id,seat_number,user_id,allocation_order)
            VALUES(%s,%s,%s,%s)""",(period,slot,user,user))

    def wait_blocked(self, writer):
        end = monotonic()+3
        while not writer.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted
              AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
            self.assertLess(monotonic(),end)

    def test_two_stores_refund_then_revoke_then_late_history(self):
        a,p,_,_ = self.buy()
        b,q,_,_ = self.buy(store='play_store')
        self.assertEqual(len(self.read().grants),2)
        for k,r,status,left in [(a,p,'refunded',1),(b,q,'revoked',0)]:
            with self.session() as l:
                l.terminate_transaction(k,r.transaction,l.state(k).version,status,self.now,self.now)
                l.record(k,replace(r,transaction='late',purchased_at=self.now-timedelta(days=30),
                                   expires_at=self.now))
            d = self.read()
            self.assertEqual(len(d.grants),left)
            self.assertIs(d.plus_quota,bool(left))
            self.assertIs(d.suppress_ads,bool(left))

    def test_no_grant_without_exact_evidence(self):
        self.buy()
        self.c.execute("UPDATE billing_subscriptions SET access_until=access_until+interval '1 day'")
        self.assertFalse(self.read().plus)
        self.c.execute("UPDATE billing_subscriptions SET access_until=access_until-interval '1 day'")
        self.c.execute("TRUNCATE billing_transactions CASCADE")
        self.assertFalse(self.read().plus)

    def test_restore_cannot_impersonate(self):
        with self.assertRaises(self.pg.errors.CheckViolation), self.session() as l:
            l.conn.execute("""INSERT INTO billing_operations(environment,store_environment,store,
                operation_type,initiator_user_id,billing_account_id,idempotency_key,request_fingerprint)
                SELECT environment,'sandbox','app_store','restore',2,id,gen_random_uuid(),repeat('x',32)::bytea
                FROM billing_accounts WHERE user_id=7""")

    def test_personal_change_cannot_impersonate(self):
        self.buy()
        with self.assertRaises(self.pg.errors.CheckViolation), self.session() as l:
            l.conn.execute("""INSERT INTO billing_operations(environment,store_environment,store,
                operation_type,initiator_user_id,billing_account_id,subscription_id,target_product_id,
                idempotency_key,request_fingerprint,expires_at,created_at)
                SELECT environment,store_environment,store,'change',2,billing_account_id,id,product_id,
                gen_random_uuid(),repeat('x',32)::bytea,now()+interval '24 hours',now()
                FROM billing_subscriptions""")

    def test_contradictory_evidence(self):
        self.buy()
        with self.assertRaises(self.pg.errors.CheckViolation), self.session() as l:
            l.conn.execute('UPDATE billing_transactions SET revoked_at=now()')

    def test_snapshot_after_terminal_commit(self):
        k,p,_,_ = self.buy()
        with self.session() as l:
            prior = l.state(k)
            l.terminate_transaction(k,p.transaction,prior.version,'revoked',self.now,self.now)
        with self.assertRaises(Conflict), self.session() as l:
            l.apply(k,prior.version,prior.snapshot)

    def test_pre_purchase_verification(self):
        k,p,_,_ = self.buy()
        with self.assertRaises(Conflict), self.session() as l:
            l.record(k,replace(p,transaction='invalid',verified_at=self.now-timedelta(days=1)))

    def test_final_slot(self):
        _,_,period = self.family()
        def add():
            with self.session() as other:
                self.seat(other,period,3,6)
        with ThreadPoolExecutor(1) as pool:
            with self.session() as l:
                self.seat(l,period,2,3)
                self.seat(l,period,3,4)
                f=pool.submit(add)
                self.wait_blocked(l.conn)
            with self.assertRaises(self.pg.errors.UniqueViolation):
                f.result(timeout=6)
        self.assertTrue(self.read(4).plus)
        self.assertFalse(self.read(6).plus)

    def test_delete_during_renewal(self):
        k,p,_ = self.family()
        def delete():
            with self.pg.connect(self.dsn) as other:
                other.execute("SET LOCAL lock_timeout='5s'")
                other.execute('DELETE FROM users WHERE id=7')
        with ThreadPoolExecutor(1) as pool:
            with self.session() as l:
                l.record(k,replace(p,transaction='renew',expires_at=self.end+timedelta(days=30)))
                f=pool.submit(delete)
                self.wait_blocked(l.conn)
                self.assertTrue(self.read(2).plus)
            f.result(timeout=6)
        self.assertTrue(self.read(2).plus)
        with self.session() as l:
            self.assertEqual(len(l.history(k)),2)

    def test_personal_is_not_limited_by_old_family_period(self):
        k,p,period = self.family()
        product = self.c.execute("""SELECT id FROM billing_products WHERE capacity=1
                                  AND store='app_store'""").fetchone()[0]
        # Expired family period in billing state, allocation worker has not closed its row.
        self.c.execute("""UPDATE billing_subscriptions SET renewal_status='scheduled_change',
               scheduled_product_id=%s,scheduled_effective_at=now(),access_until=now()""",(product,))
        personal_end = self.end + timedelta(days=30)
        with self.session() as l:
            l.record(k,replace(p,product_id=product,transaction='personal',expires_at=personal_end))
            switch = """UPDATE billing_subscriptions SET product_id=%s,family_id=NULL,
                renewal_status='renewing',scheduled_product_id=NULL,scheduled_effective_at=NULL,
                access_until=%s,last_verified_at=now()"""
            with self.assertRaisesRegex(self.pg.errors.CheckViolation, 'Close allocation period'), l.conn.transaction():
                l.conn.execute(switch,(product,personal_end))
            l.conn.execute("UPDATE billing_periods SET status='closed' WHERE id=%s",(period,))
            l.conn.execute(switch,(product,personal_end))
        self.assertFalse(self.read(2).plus)
        d = self.read()
        self.assertEqual(d.valid_until,personal_end)
        self.assertIsNone(d.grants[0].period_id)

    def test_client_write_rejected_and_rls_independent(self):
        self.buy()
        for role in ('anon','authenticated'):
            with self.assertRaises(self.pg.errors.InsufficientPrivilege), self.pg.connect(self.dsn) as c:
                c.execute('SET LOCAL ROLE '+role)
                c.execute("UPDATE billing_subscriptions SET access_status='active'")
            with self.pg.connect(self.dsn) as c:
                with c.transaction(force_rollback=True):
                    # Isolate the RLS barrier from the privilege barrier.
                    c.execute("GRANT SELECT ON billing_accounts TO "+role)
                    c.execute("SET LOCAL ROLE "+role)
                    self.assertEqual(c.execute("SELECT count(*) FROM billing_accounts").fetchone()[0],0)

    def test_recover_after_disconnect(self):
        k,p,_,_ = self.buy()
        renewal = replace(p,transaction='renew',expires_at=self.end+timedelta(days=30))
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            Ledger(c,'development').record(k,renewal)
            self.c.execute('SELECT pg_terminate_backend(%s)', (c.info.backend_pid,))
            with self.assertRaises(self.pg.OperationalError):
                c.commit()
            c.close()
        with self.session() as l:
            self.assertIsNone(l.recover_purchase(k,renewal))
            self.assertEqual(len(l.history(k)),1)
