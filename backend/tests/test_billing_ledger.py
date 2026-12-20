"""Uses the isolated schema fixture in a separate fresh fca_ledger_synthetic DB."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Barrier
from time import monotonic
from uuid import uuid4

from billing_ledger import Conflict, Ledger, Purchase, Snapshot, Source
from deletion_gate import IdentityUnavailable, lock_identity
from test_billing_schema import BillingFixture


class LedgerTests(BillingFixture):
    database = 'fca_ledger_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.execute('GRANT SELECT ON auth.users,account_deletion_jobs TO service_role')

    @contextmanager
    def session(self):
        with self.pg.connect(self.dsn) as c:
            c.execute('SET LOCAL ROLE service_role')
            c.execute("SET LOCAL lock_timeout='3s'")
            yield Ledger(c, 'development')

    def setUp(self):
        self.c.execute('TRUNCATE billing_accounts,account_deletion_jobs CASCADE')
        self.auth = self.c.execute('SELECT auth_user_id FROM users WHERE id=1').fetchone()[0]
        self.now = datetime.now(timezone.utc)
        self.end = self.now + timedelta(days=30)
        self.apple, self.google = [r[0] for r in self.c.execute(
            "SELECT id FROM billing_products WHERE plan_code='personal' ORDER BY store")]
        self.p = Purchase('tx', self.apple, self.now, self.end, self.now, 'root')
        self.snap = Snapshot(self.apple, 'active', 'renewing', self.end, self.now)

    def create(self):
        with self.session() as l:
            return l.identity(1, self.auth, create=True)

    def key(self):
        return Source('sandbox', 'app_store', 'root', self.create())

    def race(self, function):
        barrier = Barrier(2)
        def worker(i):
            barrier.wait(timeout=5)
            try:
                return function(i)
            except Conflict:
                return None
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(worker, range(2)))

    def test_lazy_cross_platform(self):
        with self.session() as l:
            self.assertIsNone(l.identity(1, self.auth))
            self.assertEqual(l.sources(1, self.auth), [])
        a, b = self.race(lambda _: self.create())
        self.assertEqual(a, b)
        self.assertNotEqual(a, self.auth)
        self.assertEqual(a.version, 4)
        self.assertEqual(self.create(), a)

    def test_fence(self):
        with self.assertRaises(IdentityUnavailable), self.session() as l:
            l.identity(1, uuid4(), create=True)
        self.c.execute('INSERT INTO account_deletion_jobs VALUES(%s)', (self.auth,))
        with self.assertRaises(IdentityUnavailable):
            self.create()

    def test_wrong_deployment_and_product(self):
        k = self.key()
        with self.assertRaises(Conflict), self.session() as l:
            l.record(replace(k, store_environment='production'), self.p)
        with self.assertRaises(self.pg.IntegrityError), self.session() as l:
            l.record(k, replace(self.p, product_id=self.google))
        with self.session() as l:
            self.assertIsNone(l.state(k))

    def test_two_stores(self):
        k = self.key()
        g = replace(k, store='play_store')
        with self.session() as l:
            a = l.record(k, self.p)
        with self.session() as l:
            b = l.record(g, replace(self.p, product_id=self.google))
        self.assertNotEqual(a, b)
        with self.session() as l:
            self.assertCountEqual(l.sources(1, self.auth), [k, g])
            self.assertNotEqual(l.state(k).subscription_id, l.state(g).subscription_id)

    def test_competing_owners(self):
        k = self.key()
        other = self.c.execute("INSERT INTO billing_accounts(environment,user_id) "
                               "VALUES('development',2) RETURNING provider_user_id").fetchone()[0]
        def attempt(i):
            with self.session() as l:
                return l.record(k if i else replace(k, provider_user_id=other), self.p)
        self.assertEqual(self.race(attempt).count(None), 1)

    def test_concurrent_retry(self):
        k = self.key()
        def attempt(_):
            with self.session() as l:
                return l.record(k, self.p)
        a, b = self.race(attempt)
        self.assertIsNotNone(a)
        self.assertEqual(a, b)
        with self.session() as l:
            self.assertEqual(len(l.history(k)), 1)
            self.assertEqual(l.state(k).version, 2)

    def test_unknown_outcomes(self):
        k = self.key()
        for committed in (False, True):
            with self.assertRaises(ConnectionError):
                with self.session() as l:
                    tx = l.record(k, self.p)
                    if not committed:
                        raise ConnectionError()
                raise ConnectionError()
            with self.session() as l:
                self.assertEqual(l.recover_purchase(k, self.p), tx if committed else None)
        with self.assertRaises(Conflict), self.session() as l:
            l.record(k, replace(self.p, original='other'))

    def test_reverse_delivery(self):
        k = self.key()
        with self.session() as l:
            l.record(k, self.p)
            expired = l.apply(k, 2, replace(self.snap, access='expired', verified_at=self.end))
        with self.session() as l:
            l.record(k, replace(self.p, transaction='older', purchased_at=self.now-timedelta(days=30),
                                expires_at=self.now))
            self.assertEqual(l.history(k)[0][1], 'older')
            self.assertEqual(l.state(k).snapshot, expired.snapshot)
        with self.assertRaises(Conflict), self.session() as l:
            l.apply(k, 4, self.snap)

    def test_version_race_and_recovery(self):
        k = self.key()
        with self.session() as l:
            l.record(k, self.p)
        def update(i):
            with self.session() as l:
                return l.apply(k, 2, replace(self.snap, renewal='renewing' if i else 'cancelled'))
        results = self.race(update)
        self.assertEqual(results.count(None), 1)
        with self.session() as l:
            state = l.state(k)
            self.assertIn(state, results)
            self.assertEqual(l.apply(k, 2, state.snapshot), state)

    def test_chain_and_revocation(self):
        k = self.key()
        with self.session() as l:
            tx = l.record(k, self.p)
        nxt = replace(self.p, transaction='next', previous=tx, purchased_at=self.end,
                      expires_at=self.end+timedelta(days=30), verified_at=self.end)
        with self.assertRaises(Conflict), self.session() as l:
            l.record(replace(k, chain='other'), nxt)
        with self.session() as l:
            l.record(k, nxt)
            self.assertEqual(l.history(k)[1][-1], tx)
            for _ in range(2):
                self.assertEqual(l.terminate_transaction(k, 'tx', 3, 'refunded', self.now, self.now), tx)
            self.assertEqual(l.record(k, self.p), tx)
            self.assertEqual(l.history(k)[0][5], 'refunded')
            self.assertEqual(l.state(k).version, 4)

    def test_waiting_for_deletion(self):
        with ThreadPoolExecutor(1) as pool:
            with self.pg.connect(self.dsn) as writer:
                lock_identity(writer, self.auth, exclusive=True)
                pending = pool.submit(self.create)
                deadline = monotonic() + 2
                while not writer.execute("""
                    SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
                      AND NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))
                """).fetchone()[0]:
                    self.assertLess(monotonic(), deadline)
                writer.execute('INSERT INTO account_deletion_jobs VALUES(%s)', (self.auth,))
            with self.assertRaises(IdentityUnavailable):
                pending.result(timeout=5)
        self.assertEqual(self.c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 0)

    def test_no_unbacked_extension(self):
        k = self.key()
        with self.session() as l:
            l.record(k, self.p)
        with self.assertRaises(Conflict), self.session() as l:
            l.apply(k, 2, replace(self.snap, until=self.end+timedelta(days=1)))

    def test_no_implicit_autocommit_or_stale_snapshot(self):
        with self.assertRaises(RuntimeError):
            Ledger(self.c, 'development').identity(1, self.auth, create=True)
        with self.pg.connect(self.dsn) as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            with self.assertRaises(RuntimeError):
                Ledger(c, 'development').identity(1, self.auth, create=True)

    def test_revenuecat_detached_scope_and_ownership_fence(self):
        import asyncio
        import json
        import httpx
        import revenuecat_adapter as rc
        from test_revenuecat_adapter import settings, sample, page

        self.c.execute('INSERT INTO users(id) VALUES(101)')
        auth = self.c.execute('SELECT auth_user_id FROM users WHERE id=101').fetchone()[0]
        self.c.execute('INSERT INTO auth.users VALUES(%s)', (auth,))
        config = settings()
        config['FCA_REVENUECAT_DEVELOPMENT_PRODUCT_IDS'] = json.dumps({str(self.apple): 'prodA'})
        with self.session() as ledger:
            payer = ledger.identity(101, auth, create=True)
            owner = rc.account(ledger, payer)
            client = rc.RevenueCat.from_catalog(ledger, environ=config)
        source = Source('sandbox', 'app_store', 'stable', payer)
        sub, txs = sample(payer)

        def serve(req):
            self.assertTrue(ledger.conn.closed)
            return page(req, [sub] if req.url.path.endswith('/subscriptions') else txs)

        result, = asyncio.run(client.read(owner, verified_new=(rc.Anchor(source, 'subA.0'),),
                                           transport=httpx.MockTransport(serve)))
        with self.session() as ledger:
            ledger.record(result.source, result.purchases[0])
        other = replace(source, provider_user_id=self.create())
        with self.assertRaises(Conflict), self.session() as ledger:
            ledger.record(other, result.purchases[0])
        self.c.execute('DELETE FROM users WHERE id=101')
        with self.session() as ledger:
            owner = rc.account(ledger, payer)
        self.assertTrue(owner.detached)
        self.assertEqual(owner.anchors, (rc.Anchor(source, 'subA.0'),))
        result, = asyncio.run(client.read(owner, transport=httpx.MockTransport(serve)))
        with self.session() as ledger:
            self.assertIsNotNone(ledger.recover_purchase(source, result.purchases[0]))
        with self.assertRaises(Conflict), self.session() as ledger:
            ledger.record(replace(source, chain='new'), replace(result.purchases[0], transaction='new'))

    def test_deleted_payer(self):
        self.c.execute('INSERT INTO users(id) VALUES(100)')
        auth = self.c.execute('SELECT auth_user_id FROM users WHERE id=100').fetchone()[0]
        self.c.execute('INSERT INTO auth.users VALUES(%s)', (auth,))
        with self.session() as l:
            k = Source('sandbox','app_store','root',l.identity(100, auth, create=True))
        with self.session() as l:
            l.record(k, self.p)
        self.c.execute('DELETE FROM users WHERE id=100')
        with self.assertRaises(IdentityUnavailable), self.session() as l:
            l.identity(100, auth)
        with self.session() as l:
            l.record(k, replace(self.p, transaction='renew'))
            self.assertEqual(len(l.history(k)), 2)
        with self.assertRaises(Conflict), self.session() as l:
            l.record(replace(k, chain='new'), replace(self.p, transaction='new'))
