"""Integrated paid cycles on a disposable PostgreSQL instance. No store calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from time import monotonic
from uuid import uuid4

from billing_entitlements import resolve
from billing_family import FamilyBilling
from billing_ledger import Conflict, Ledger, Purchase, Snapshot, Source
from test_billing_schema import BillingFixture


class FamilyTests(BillingFixture):
    database = 'fca_family_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.execute("GRANT SELECT ON auth.users,account_deletion_jobs TO service_role")

    def setUp(self):
        self.c.execute("""TRUNCATE billing_accounts CASCADE;
            INSERT INTO families VALUES(10,1) ON CONFLICT(id) DO UPDATE SET created_by_user_id=1;
            INSERT INTO users(id,family_id) SELECT i,10 FROM generate_series(1,10) i
              ON CONFLICT(id) DO UPDATE SET family_id=10;
            INSERT INTO auth.users SELECT auth_user_id FROM users ON CONFLICT DO NOTHING""")
        self.actors = {u:(u,a) for u,a in self.c.execute('SELECT id,auth_user_id FROM users')}
        self.products = dict(self.c.execute("SELECT capacity,id FROM billing_products WHERE store='app_store'"))
        with self.session() as f:
            payer = f.ledger.identity(*self.actors[1],create=True)
        self.key = Source('sandbox','app_store','cycle',payer)

    @contextmanager
    def session(self):
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            c.execute("SET LOCAL lock_timeout='4s'")
            yield FamilyBilling(Ledger(c,'development'))

    def state(self):
        with self.session() as f:
            return f.ledger.state(self.key)

    def grant(self,u):
        with self.session() as f:
            return resolve(f.db,'development',*self.actors[u])

    def receipt(self,cap,seconds=3600):
        with self.session() as f:
            now = f._now()
            product = self.products[cap]
            p = Purchase(str(uuid4()),product,now,now+timedelta(seconds=seconds),now)
            tx = f.ledger.record(self.key,p)
        return tx,Snapshot(product,'active','renewing',p.expires_at,now)

    def intent(self,cap):
        # Simulate the future adapter's durable pre-store intent, never a provider call.
        with self.session() as f:
            return f.db.execute("""INSERT INTO billing_operations(environment,store_environment,store,
                operation_type,initiator_user_id,billing_account_id,family_id,target_product_id,
                idempotency_key,request_fingerprint,status)
                SELECT environment,'sandbox','app_store','purchase',1,id,10,%s,gen_random_uuid(),
                repeat('x',32)::bytea,'store_pending' FROM billing_accounts WHERE user_id=1
                RETURNING id""",(self.products[cap],)).fetchone()[0]

    def start(self,cap=3,seconds=3600):
        op = self.intent(cap)
        tx,snap = self.receipt(cap,seconds)
        with self.session() as f:
            s = f.ledger.apply(self.key,self.state().version,snap)
        with self.session() as f:
            return f.start(self.key,s.version,self.actors[1],10,tx,op)

    def request(self,ids,action='allocate',target=None,actor=1,token=None,version=None):
        v = version or self.state().version
        with self.session() as f:
            return f.request(self.key,v,self.actors[actor],token or uuid4(),ids,
                             action=action,target=self.products.get(target))

    def approve(self,op,actor=1,dispatch=False):
        with self.session() as f:
            return f.approve(self.key,self.actors[actor],op,dispatch=dispatch)

    def sync(self):
        with self.session() as f:
            return f.sync(self.key)

    def change(self,snap,**kw):
        v = self.state().version
        with self.session() as f:
            return f.transition(self.key,v,snap,**kw)

    def wait_end(self):
        end = self.state().snapshot.until
        self.c.execute("SELECT pg_sleep(greatest(0,extract(epoch FROM %s-clock_timestamp())))",(end,))

    def renew(self,cap,seconds=3600):
        self.wait_end()
        tx,snap = self.receipt(cap,seconds)
        return self.change(snap,tx=tx,renewal=True)

    def renew_after_actions(self, cap, member):
        """End a synthetic paid cycle only after its business actions finish.

        Keep the receipt, allocation and operation dates aligned. No change to
        the DB clock, seat choices, approval decisions or renewal implementation.
        Deadline and real-time expiry tests still use wait_end directly.
        """
        state = self.state()
        sid, end = state.subscription_id, state.snapshot.until
        self.assertIsNone(state.snapshot.scheduled_product)
        self.assertTrue(self.grant(member).plus)
        with self.c.transaction():
            boundary = self.c.execute('SELECT clock_timestamp()').fetchone()[0]
            self.assertLess(boundary, end)
            for query in (
                "UPDATE billing_transactions SET expires_at=%s WHERE subscription_id=%s AND expires_at=%s",
                "UPDATE billing_periods SET ends_at=%s WHERE subscription_id=%s AND ends_at=%s AND status='open'",
                "UPDATE billing_subscriptions SET access_until=%s WHERE id=%s AND access_until=%s",
            ):
                self.assertEqual(self.c.execute(query,(boundary,sid,end)).rowcount,1)
            self.c.execute("""UPDATE billing_operations SET effective_at=%s,
                expires_at=least(created_at+interval '24 hours',%s)
                WHERE subscription_id=%s AND effective_at=%s""",(boundary,boundary,sid,end))
        self.assertFalse(self.grant(member).plus)
        return self.renew(cap)

    def members(self):
        return [r[0] for r in self.c.execute("""SELECT user_id FROM billing_seats x JOIN billing_periods p
            ON p.id=x.period_id WHERE p.status='open' ORDER BY x.allocation_order""")]

    def test_three_periods(self):
        self.start()
        self.request([4,2,3])
        self.assertFalse(self.grant(1).plus)
        self.c.execute("UPDATE users SET family_id=20 WHERE id=2")
        self.sync()
        self.assertFalse(self.grant(2).plus)
        with self.assertRaises(Conflict):
            self.request([6])
        self.c.execute("UPDATE users SET family_id=10 WHERE id=2")
        self.sync()
        self.assertTrue(self.grant(2).plus)
        self.c.execute("UPDATE users SET family_id=NULL WHERE id=3")
        self.renew_after_actions(3,2)
        self.assertEqual(self.members(),[4,2])
        self.request([6])
        self.request([7,6,2],'next_period')
        self.assertFalse(self.grant(7).plus)
        self.renew_after_actions(3,2)
        self.assertEqual(self.members(),[7,6,2])
        self.assertFalse(self.grant(4).plus)
        self.assertTrue(self.grant(7).plus)

    def test_upgrade_external_downgrade(self):
        self.start()
        self.request([4,2,3])
        old = self.grant(4).grants[0]
        self.c.execute("UPDATE families SET created_by_user_id=7 WHERE id=10")
        self.c.execute("UPDATE users SET family_id=NULL WHERE id=1")
        tx,snap = self.receipt(5)
        self.change(snap,tx=tx)
        self.assertEqual(self.grant(4).grants[0].period_id,old.period_id)
        self.assertEqual(self.members(),[4,2,3])
        self.request([7,6],actor=7)
        self.assertTrue(self.grant(7).plus)
        self.renew_after_actions(3,4)
        self.assertEqual(self.members(),[4,2,3])
        self.assertFalse(self.grant(7).plus)

    def test_payer_approval_and_choice(self):
        s = self.start(5,1.5)
        self.request([2,3,4,5,6])
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        with self.assertRaises(Conflict):
            self.request([], 'change',3,actor=2)
        op = self.request([6,4,3],'change',3,actor=2)
        with self.assertRaises(Conflict):
            self.approve(op,actor=2)
        self.assertEqual(self.approve(op),'authorized')
        self.assertEqual(self.approve(op,dispatch=True),'store_pending')
        with self.assertRaises(Conflict):
            self.approve(op,dispatch=True)
        self.c.execute('UPDATE families SET created_by_user_id=3 WHERE id=10')
        self.sync()
        scheduled = replace(s.snapshot,renewal='scheduled_change',scheduled_product=self.products[3],
                            effective_at=s.snapshot.until,verified_at=self.c.execute('SELECT now()').fetchone()[0])
        self.change(scheduled,operation=op)
        self.assertTrue(self.grant(5).plus)
        self.renew(3)
        self.assertEqual(self.members(),[6,4,3])

    def test_manager_replacement(self):
        self.start()
        op=self.request([], 'change',5)
        self.assertEqual(self.approve(op),'authorized')
        self.c.execute('UPDATE families SET created_by_user_id=3 WHERE id=10')
        self.assertEqual(self.approve(op,dispatch=True),'cancelled')
        with self.assertRaises(Conflict):
            self.request([4])
        self.request([4],actor=3)

    def test_deadline(self):
        self.start(seconds=0.7)
        op=self.request([], 'change',5)
        self.wait_end()
        self.assertEqual(self.approve(op),'expired')

    def test_family_to_personal(self):
        self.start(seconds=0.8)
        self.request([2])
        tx,personal=self.receipt(1)
        with self.assertRaises(Conflict):
            self.change(personal,tx=tx,renewal=True)
        self.assertTrue(self.grant(2).plus)
        self.renew(1)
        self.assertFalse(self.grant(2).plus)
        self.assertTrue(self.grant(1).plus)
        self.assertEqual(self.members(),[])

    def test_grace_recovery(self):
        s=self.start(seconds=0.7)
        self.request([2])
        self.wait_end()
        self.assertFalse(self.grant(2).plus)
        grace=replace(s.snapshot,access='grace',grace_until=s.snapshot.until+timedelta(hours=1),
                      verified_at=self.c.execute('SELECT now()').fetchone()[0])
        self.change(grace)
        self.assertTrue(self.grant(2).plus)
        self.assertTrue(self.grant(2).grants[0].grace)
        self.renew(3)
        self.assertFalse(self.grant(2).grants[0].grace)
        with self.assertRaises(Conflict):
            self.change(grace)

    def test_delete_member_payer_family(self):
        self.start()
        self.request([2,3,4])
        self.c.execute('DELETE FROM users WHERE id=3')
        with self.assertRaises(Conflict):
            self.request([5])
        self.c.execute("""UPDATE families SET created_by_user_id=2 WHERE id=10;
                        DELETE FROM chat_requests WHERE user_id=1; DELETE FROM users WHERE id=1""")
        self.assertTrue(self.grant(2).plus)
        self.renew_after_actions(3,2)
        self.assertEqual(self.members(),[2,4])
        self.c.execute('UPDATE users SET family_id=NULL; DELETE FROM families WHERE id=10')
        self.assertEqual(self.state().ownership,'orphaned')
        self.assertFalse(self.grant(2).plus)
        with self.assertRaises(Conflict):
            self.request([2],actor=2)

    def test_retry_stale_and_wrong_family(self):
        s=self.start()
        token=uuid4()
        first=self.request([2],token=token,version=s.version)
        self.assertEqual(first,self.request([2],token=token,version=s.version))
        with self.assertRaises(Conflict):
            self.request([3],token=token,version=s.version)
        with self.assertRaises(Conflict):
            self.request([3],version=s.version)
        self.c.execute('UPDATE users SET family_id=20 WHERE id=4')
        with self.assertRaises(Conflict):
            self.request([3,4])
        self.assertEqual(self.members(),[2])

    def test_lost_manager_before_binding(self):
        op=self.intent(3)
        tx,snap=self.receipt(3)
        with self.session() as f:
            s=f.ledger.apply(self.key,2,snap)
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        with self.assertRaises(Conflict), self.session() as f:
            f.start(self.key,s.version,self.actors[1],10,tx,op)
        self.assertEqual(self.state().ownership,'unassigned')
        self.assertFalse(self.grant(1).plus)

    def test_schedule_cancel_and_later_external_change(self):
        s=self.start(5)
        self.request([3,4,6,7,8])
        op=self.request([8,7,6],'change',3)
        self.assertEqual(self.approve(op),'authorized')
        self.assertEqual(self.approve(op,dispatch=True),'store_pending')
        scheduled=replace(s.snapshot,renewal='scheduled_change',scheduled_product=self.products[3],
                          effective_at=s.snapshot.until,verified_at=self.c.execute('SELECT now()').fetchone()[0])
        self.change(scheduled,operation=op)
        self.change(replace(s.snapshot,verified_at=self.c.execute('SELECT now()').fetchone()[0]))
        self.assertEqual(self.c.execute("SELECT review_reason FROM billing_operations WHERE id=%s",
                                        (op,)).fetchone()[0],'schedule_superseded')
        self.renew_after_actions(3,3)
        self.assertEqual(self.members(),[3,4,6])

    def test_duplicate_and_late_upgrade(self):
        self.start(seconds=2)
        self.request([2])
        tx,snap=self.receipt(5)
        v=self.state().version
        current=self.change(snap,tx=tx)
        with self.session() as f:
            self.assertEqual(f.transition(self.key,v,snap,tx=tx),current)
        with self.assertRaises(Conflict):
            self.change(snap,tx=uuid4())
        self.assertEqual(self.members(),[2])
        with self.assertRaises(Conflict):
            self.change(replace(snap,verified_at=snap.verified_at-timedelta(seconds=1)))

    def test_approval_cutoff_and_stale(self):
        self.start(seconds=172800)
        op=self.request([], 'change',5)
        self.assertEqual(self.c.execute("SELECT expires_at-created_at FROM billing_operations WHERE id=%s",
                                       (op,)).fetchone()[0],timedelta(hours=24))
        self.request([3])
        self.assertEqual(self.approve(op),'cancelled')

    def test_large_plan_and_duplicate_renewal(self):
        self.start(8,1)
        self.request([9,8,7,6,5,4,3,2])
        with self.assertRaises(Conflict):
            self.request([10])
        self.wait_end()
        tx,snap=self.receipt(8)
        v=self.state().version
        renewed=self.change(snap,tx=tx,renewal=True)
        with self.session() as f:
            self.assertEqual(f.transition(self.key,v,snap,tx=tx,renewal=True),renewed)
        self.assertEqual(self.members(),[9,8,7,6,5,4,3,2])
        self.assertEqual(self.c.execute('SELECT count(*) FROM billing_periods').fetchone()[0],2)

    def test_last_place_race(self):
        self.start()
        self.request([2,3])
        v=self.state().version
        with ThreadPoolExecutor(1) as pool:
            with self.session() as f:
                f.request(self.key,v,self.actors[1],uuid4(),[4])
                other=pool.submit(self.request,[6],version=v)
                deadline=monotonic()+3
                while not f.db.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted
                      AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
                    self.assertLess(monotonic(),deadline)
            with self.assertRaises(Conflict):
                other.result(timeout=5)
        self.assertEqual(self.members(),[2,3,4])
