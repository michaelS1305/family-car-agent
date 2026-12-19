"""PostgreSQL 17 only. Disposable network-isolated cluster, never an application DSN."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2] / 'supabase/manual_migrations'
DSN = 'postgresql://micha@127.0.0.1:5432/fca_billing_synthetic'


def sql(suffix=''):
    return (ROOT / ('2026121801_billing' + suffix + '.sql')).read_text(encoding='utf8')


def checks(conn, suffix):
    cur = conn.execute(sql(suffix))
    while cur.description is None:
        assert cur.nextset()
    result = dict(zip([c.name for c in cur.description], cur.fetchone()))
    if not all(result.values()):
        raise AssertionError(result)


@unittest.skipUnless(os.getenv('FCA_BILLING_SYNTHETIC') == '1', 'Requires isolated local PostgreSQL')
class BillingFixture(unittest.TestCase):
    database = 'fca_billing_synthetic'
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.pg = psycopg
        if cls.database not in ('fca_billing_synthetic', 'fca_ledger_synthetic',
                                'fca_entitlement_synthetic', 'fca_journey_synthetic',
                                'fca_family_synthetic', 'fca_quota_synthetic', 'fca_ads_billing_synthetic',
                                'fca_lifecycle_synthetic', 'fca_notices_synthetic',
                                'fca_webhooks_synthetic'):
            raise RuntimeError('Disposable database required')
        cls.dsn = DSN.replace('fca_billing_synthetic', cls.database)
        c = cls.c = psycopg.connect(cls.dsn, autocommit=True)
        cls.addClassCleanup(c.close)
        state = c.execute("SELECT current_database(),current_setting('server_version_num')::int/10000,"
                          "to_regclass('public.users'),to_regclass('public.billing_accounts')").fetchone()
        if state != (cls.database, 17, None, None):
            raise RuntimeError('Fresh disposable cluster required')
        for role in ('anon', 'authenticated', 'service_role'):
            if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone():
                c.execute('CREATE ROLE ' + role + (' BYPASSRLS' if role == 'service_role' else ''))
        c.execute("""
            CREATE TABLE families(id integer PRIMARY KEY,created_by_user_id integer);
            CREATE SCHEMA auth;
            CREATE TABLE auth.users(id uuid PRIMARY KEY);
            CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);
            CREATE TABLE users(id integer PRIMARY KEY, family_id integer REFERENCES families,
              auth_user_id uuid DEFAULT gen_random_uuid(), member_public_id uuid DEFAULT gen_random_uuid());
            CREATE TABLE chat_requests(id bigserial PRIMARY KEY,request_id uuid DEFAULT gen_random_uuid(),
              user_id integer REFERENCES users,family_id integer,content_removed_at timestamptz, final_response jsonb,
              status text DEFAULT 'completed',created_at timestamptz DEFAULT clock_timestamp(),
              completed_at timestamptz DEFAULT clock_timestamp());
            GRANT USAGE ON SCHEMA public,auth TO service_role;
            GRANT SELECT,UPDATE ON users,families,chat_requests TO service_role;
            ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO PUBLIC,anon,authenticated,service_role;
        """)
        c.execute((ROOT / '2026120601_chat_ads.sql').read_text(encoding='utf8'))
        c.execute("""
            INSERT INTO families VALUES(10,1),(20,5);
            INSERT INTO users(id,family_id) SELECT i,CASE WHEN i=5 THEN 20 ELSE 10 END FROM generate_series(1,6) i;
            INSERT INTO auth.users SELECT auth_user_id FROM users;
            INSERT INTO ad_user_state VALUES('development',1,1,4,1);
            INSERT INTO chat_requests(user_id,family_id) VALUES(1,10);
        """)
        with unittest.TestCase().assertRaises(psycopg.errors.RaiseException):
            c.execute(sql())
        c.execute('ROLLBACK')
        c.execute("SET fca.billing_environment='development'")
        checks(c, '_preflight')
        # Force a late DDL conflict and prove all previous DDL rolled back.
        c.execute('ALTER TABLE chat_requests ADD ad_epoch bigint')
        with unittest.TestCase().assertRaises(psycopg.errors.DuplicateColumn):
            c.execute(sql())
        c.execute('ROLLBACK')
        if c.execute("SELECT to_regclass('public.billing_accounts')").fetchone()[0]:
            raise AssertionError('partial migration')
        c.execute('ALTER TABLE chat_requests DROP COLUMN ad_epoch')
        c.execute(sql())
        checks(c, '_postflight')
        c.execute("""
            INSERT INTO billing_products(environment,store_environment,store,store_product_id,
              base_plan_id,plan_code,capacity)
            SELECT 'development','sandbox',store,plan,CASE WHEN store='play_store' THEN 'monthly' END,plan,cap
            FROM (VALUES ('personal',1),('family_s',3),('family_m',5),('family_l',8)) p(plan,cap)
            CROSS JOIN (VALUES ('app_store'),('play_store')) s(store);
        """)


class BillingSchema(BillingFixture):
    def setUp(self):
        self.c.execute('RESET ROLE; TRUNCATE billing_accounts,billing_events CASCADE')
        self.c.execute('SET ROLE service_role')
        self.account = self.one("INSERT INTO billing_accounts(environment,user_id) VALUES('development',1) RETURNING id")
        self.product = self.one("SELECT id FROM billing_products WHERE plan_code='family_s' AND store='app_store'")

    def tearDown(self):
        self.c.execute('RESET ROLE')

    def one(self, query, *args):
        return self.c.execute(query, args).fetchone()[0]

    def reject(self, query, *args):
        with self.assertRaises(self.pg.IntegrityError):
            self.c.execute(query, args)

    def subscription(self, family=10, product=None, store='app_store'):
        return self.one("""INSERT INTO billing_subscriptions
            (environment,store_environment,billing_account_id,store,chain_reference,product_id,
             family_id,ownership_status,access_status,access_until,last_verified_at)
            VALUES('development','sandbox',%s,%s,%s,%s,%s,'bound','active',now()+interval '1 month',now())
            RETURNING id""", self.account, store, str(uuid4()), product or self.product, family)

    def transaction(self, sub):
        return self.one("""INSERT INTO billing_transactions
            (environment,store_environment,store,subscription_id,store_transaction_id,product_id,
             purchased_at,transaction_status,verified_at)
            VALUES('development','sandbox','app_store',%s,%s,%s,now(),'verified',now()) RETURNING id""",
            sub, str(uuid4()), self.product)

    def period(self):
        self.sub = self.subscription()
        self.tx = self.transaction(self.sub)
        return self.one("""INSERT INTO billing_periods(subscription_id,period_number,starts_at,ends_at,
            capacity,status,opening_transaction_id) VALUES(%s,1,now()-interval '1 hour',
            now()+interval '1 month',3,'open',%s) RETURNING id""", self.sub, self.tx)

    seat = 'INSERT INTO billing_seats(period_id,seat_number,user_id,allocation_order) VALUES(%s,%s,%s,%s)'
    event = """INSERT INTO billing_events(environment,store_environment,store,provider_app_ref,
        provider_event_id,event_type,facts,facts_fingerprint)
        VALUES('development','sandbox','app_store','test',%s,'INITIAL_PURCHASE',%s,repeat('x',32)::bytea) RETURNING id"""
    operation = """INSERT INTO billing_operations(environment,store_environment,store,operation_type,
        initiator_user_id,billing_account_id,family_id,target_product_id,idempotency_key,request_fingerprint)
        VALUES('development','sandbox','app_store','purchase',1,%s,10,%s,%s,repeat('y',32)::bytea) RETURNING id"""

    def race(self, query, args):
        barrier = Barrier(2)

        def contender(params):
            with self.pg.connect(DSN, autocommit=True) as conn:
                conn.execute("SET ROLE service_role; SET statement_timeout='5s'")
                barrier.wait(timeout=5)
                try:
                    conn.execute(query, params)
                    return 'ok'
                except self.pg.errors.UniqueViolation:
                    return 'duplicate'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(contender, args)), ['ok','duplicate'])

    def test_free_existing_and_legacy_writer(self):
        import chat_ads

        class Pool:
            @contextmanager
            def connection(self, **kwargs):
                with self_outer.pg.connect(DSN) as conn:
                    yield conn
        self_outer = self
        user = SimpleNamespace(user_id=1, family_id=10)
        self.assertEqual(self.c.execute("SELECT completed_count,cycle_count,ad_epoch FROM ad_user_state WHERE user_id=1").fetchone(), (4,1,0))
        self.assertEqual(self.one('SELECT ad_epoch FROM chat_requests WHERE id=1'), 0)
        self.assertFalse(self.one('SELECT enabled FROM billing_plus_limits'))
        self.assertFalse(self.one('SELECT bool_or(enabled) FROM billing_products'))
        self.c.execute('RESET ROLE')
        with patch.dict(os.environ, {'FCA_ENVIRONMENT':'development'}, clear=True):
            self.assertEqual(chat_ads.policy_status(Pool(),user)['status'], 'disabled')
            self.c.execute("INSERT INTO ad_user_state(environment,user_id,policy_version) VALUES('development',2,1)")
            self.assertEqual(self.one('SELECT ad_epoch FROM ad_user_state WHERE user_id=2'),0)
            self.c.execute("DELETE FROM ad_policies WHERE environment='production'")
            self.c.execute("INSERT INTO ad_policies(environment,mode,frequency) VALUES('production','test',1)")
        with patch.dict(os.environ, {'FCA_ENVIRONMENT':'production'}, clear=True):
            started = datetime.now(timezone.utc)
            with Pool().connection() as conn:
                rid,key = conn.execute('INSERT INTO chat_requests(user_id,family_id) VALUES(1,10) RETURNING id,request_id').fetchone()
                chat_ads.stamp_completed(conn,user,rid)
            chat_ads.synchronize(Pool(),user)
            self.assertEqual(chat_ads.claim(Pool(),user,key,started)['status'],'granted')
            self.assertEqual(chat_ads.claim(Pool(),user,key,started)['status'],'already_consumed')

    def test_isolation(self):
        self.reject("INSERT INTO billing_accounts(environment,user_id) VALUES('production',2)")
        self.reject(self.event.replace("'sandbox'","'production'"),'e','{}')
        self.c.execute('RESET ROLE')
        self.reject("INSERT INTO billing_plus_limits(environment,store_environment) VALUES('production','production')")
        self.reject("INSERT INTO billing_products(environment,store_environment,store,store_product_id,plan_code,capacity) VALUES('development','production','app_store','x','personal',1)")

    def test_roles_and_immutable_columns(self):
        for role in ('anon','authenticated','service_role'):
            self.c.execute('RESET ROLE; SET ROLE '+role)
            with self.assertRaises(self.pg.errors.InsufficientPrivilege):
                self.c.execute('UPDATE billing_accounts SET user_id=2')
            with self.assertRaises(self.pg.errors.InsufficientPrivilege):
                self.c.execute('DELETE FROM billing_seats')
            if role!='service_role':
                with self.assertRaises(self.pg.errors.InsufficientPrivilege):
                    self.c.execute('SELECT * FROM billing_events')

    def test_account_and_product_keys(self):
        self.reject("INSERT INTO billing_accounts(environment,user_id) VALUES('development',1)")
        self.c.execute('RESET ROLE')
        self.reject('INSERT INTO billing_products SELECT gen_random_uuid(),environment,store_environment,store,store_product_id,base_plan_id,plan_code,capacity,billing_period,enabled,created_at FROM billing_products WHERE id=%s',self.product)

    def test_two_stores_and_single_family(self):
        for store in ('app_store','play_store'):
            pid = self.one("SELECT id FROM billing_products WHERE plan_code='personal' AND store=%s",store)
            self.subscription(None,pid,store)
        self.subscription()
        with self.assertRaises(self.pg.errors.UniqueViolation):
            self.subscription()
        with self.assertRaises(self.pg.errors.ForeignKeyViolation):
            self.subscription(20,store='play_store')
        self.assertEqual(self.one('SELECT count(*) FROM billing_subscriptions'),3)

    def test_seat_constraints(self):
        p = self.period()
        self.c.execute(self.seat,(p,1,2,1))
        for row in [(p,2,2,2),(p,1,3,2),(p,4,3,3),(p,2,5,2),(p,2,4,1),(p,2,None,3)]:
            self.reject(self.seat,*row)
        self.c.execute("UPDATE billing_seats SET status='member_left',detached_at=now()")
        self.reject(self.seat,p,1,3,2)
        self.c.execute("UPDATE billing_seats SET status='assigned',detached_at=NULL")
        self.assertEqual(self.one('SELECT user_id FROM billing_seats'),2)

    def test_seat_race(self):
        p = self.period()
        self.race(self.seat,[(p,3,2,1),(p,3,4,2)])

    def test_purchase_race(self):
        self.race(self.operation,[(self.account,self.product,uuid4()) for _ in range(2)])

    def test_selection_and_idempotency(self):
        key=uuid4()
        op=self.one(self.operation,self.account,self.product,key)
        self.c.execute('INSERT INTO billing_selections(operation_id,position,user_id) VALUES(%s,1,2)',(op,))
        for pos,uid in [(4,3),(2,2),(2,5)]:
            self.reject('INSERT INTO billing_selections(operation_id,position,user_id) VALUES(%s,%s,%s)',op,pos,uid)
        self.c.execute("UPDATE billing_operations SET status='cancelled'")
        self.reject(self.operation,self.account,self.product,key)

    def test_period_overlap_and_upgrade(self):
        p=self.period()
        self.c.execute(self.seat,(p,1,2,1))
        self.reject('UPDATE billing_periods SET capacity=5')
        self.c.execute("UPDATE billing_subscriptions SET product_id=(SELECT id FROM billing_products WHERE plan_code='family_m' AND store='app_store')")
        self.c.execute('UPDATE billing_periods SET capacity=5')
        self.c.execute(self.seat,(p,5,3,2))
        self.reject('UPDATE billing_periods SET capacity=3')
        self.c.execute("UPDATE billing_periods SET status='closed'")
        self.reject("""INSERT INTO billing_periods(subscription_id,period_number,starts_at,ends_at,capacity,status,opening_transaction_id)
          VALUES(%s,2,now(),now()+interval '2 hours',5,'open',%s)""",self.sub,self.transaction(self.sub))
        self.reject(self.seat,p,4,4,3)

    def test_events(self):
        self.race(self.event,[('event','{}')]*2)
        self.reject(self.event,'other','{"subscriber_attributes":{}}')
        self.reject(self.event,'raw','{"plan":{"raw":"payload"}}')
        self.reject("UPDATE billing_events SET processing_status='leased'")
        self.c.execute("""INSERT INTO billing_deliveries(event_id,signed_at,envelope_fingerprint,delivery_kind)
            SELECT id,now(),repeat('x',32)::bytea,'first' FROM billing_events""")
        self.reject("""INSERT INTO billing_deliveries(event_id,signed_at,envelope_fingerprint,delivery_kind)
            SELECT id,now(),repeat('x',32)::bytea,'retry' FROM billing_events""")

    def test_transactions(self):
        sub=self.subscription()
        self.transaction(sub)
        self.reject("""INSERT INTO billing_transactions(subscription_id,environment,store_environment,store,
          product_id,store_transaction_id,purchased_at,transaction_status,verified_at)
          SELECT subscription_id,environment,store_environment,store,product_id,store_transaction_id,
          purchased_at,transaction_status,verified_at FROM billing_transactions""")
        self.reject("UPDATE billing_subscriptions SET family_id=20")

    def test_deletion_keeps_slot_and_source(self):
        p=self.period()
        self.c.execute(self.seat,(p,1,1,1))
        with self.pg.connect(DSN) as c:
            c.execute('DELETE FROM chat_requests WHERE user_id=1')
            c.execute('DELETE FROM users WHERE id=1')
            self.assertEqual(c.execute('SELECT user_id,status FROM billing_accounts').fetchone(),(None,'detached'))
            self.assertEqual(c.execute('SELECT user_id,status FROM billing_seats').fetchone(),(None,'member_deleted'))
            self.assertEqual(c.execute('SELECT family_id FROM billing_subscriptions').fetchone(),(10,))
            with self.assertRaises(self.pg.errors.UniqueViolation), c.transaction():
                c.execute(self.seat,(p,1,3,2))
            c.execute("UPDATE users SET family_id=NULL WHERE family_id=10")
            c.execute('DELETE FROM families WHERE id=10')
            self.assertEqual(c.execute('SELECT family_id,ownership_status FROM billing_subscriptions').fetchone(),(None,'orphaned'))
            with self.assertRaises(self.pg.errors.CheckViolation), c.transaction():
                c.execute('UPDATE billing_subscriptions SET family_id=20')
            c.rollback()

    def test_manager_and_payer(self):
        other = self.one("INSERT INTO billing_accounts(environment,user_id) VALUES('development',2) RETURNING id")
        self.reject(self.operation,other,self.product,uuid4())
        self.reject(self.operation.replace("',1,%s,10", "',2,%s,10"),other,self.product,uuid4())
        self.reject(self.operation.replace(",10,%s",",20,%s"),self.account,self.product,uuid4())

    def test_approval_deadlines(self):
        sub = self.subscription()
        statement = """INSERT INTO billing_operations(environment,store_environment,store,operation_type,
           initiator_user_id,billing_account_id,family_id,subscription_id,target_product_id,idempotency_key,
           request_fingerprint,status,created_at,effective_at,expires_at)
           VALUES('development','sandbox','app_store','change',1,%s,10,%s,%s,gen_random_uuid(),
           repeat('x',32)::bytea,'awaiting_payer',now(),now()+%s*interval '1 hour',now()+%s*interval '1 hour')"""
        for effective,expires in [(25,25),(8,24),(24,0)]:
            self.reject(statement,self.account,sub,self.product,effective,expires)
        for effective,expires in [(30,24),(8,8)]:
            self.c.execute(statement,(self.account,sub,self.product,effective,expires))
            self.reject("UPDATE billing_operations SET status='authorized' WHERE status='awaiting_payer'")
            self.reject("UPDATE billing_operations SET approved_at=expires_at,status='authorized' WHERE status='awaiting_payer'")
            self.c.execute("UPDATE billing_operations SET approved_at=now(),status='authorized' WHERE status='awaiting_payer'")
            self.c.execute("UPDATE billing_operations SET status='completed' WHERE status='authorized'")

    def test_parallel_family_sources(self):
        query = """INSERT INTO billing_subscriptions
           (environment,store_environment,billing_account_id,store,chain_reference,product_id,
            family_id,ownership_status,access_status,access_until,last_verified_at)
           VALUES('development','sandbox',%s,%s,%s,%s,10,'bound','grace',now(),now())"""
        second = self.one("SELECT id FROM billing_products WHERE store='play_store' AND plan_code='family_s'")
        self.reject(query,self.account,'app_store','no-grace',self.product)
        query = query.replace("access_until,last_verified_at","access_until,last_verified_at,grace_until").replace(
            "now(),now())","now(),now(),now()+interval '1 hour')")
        self.race(query,[(self.account,'app_store','first',self.product),(self.account,'play_store','second',second)])

    def test_unrelated_event_cannot_back_transaction(self):
        sub=self.subscription()
        event=self.one(self.event,'source','{}')
        self.c.execute('UPDATE billing_events SET subscription_id=%s,billing_account_id=%s',(sub,self.account))
        other=self.subscription(20)
        query="""INSERT INTO billing_transactions(subscription_id,environment,store_environment,store,
          product_id,store_transaction_id,purchased_at,transaction_status,verified_at,source_event_id)
          VALUES(%s,'development','sandbox','app_store',%s,'test',now(),'verified',now(),%s)"""
        self.reject(query,other,self.product,event)
        self.c.execute(query,(sub,self.product,event))

    def test_family_to_personal_not_early(self):
        self.subscription()
        personal=self.one("SELECT id FROM billing_products WHERE plan_code='personal' AND store='app_store'")
        switch="""UPDATE billing_subscriptions SET product_id=%s,family_id=NULL,scheduled_product_id=NULL,
           scheduled_effective_at=NULL,renewal_status='renewing',last_verified_at=now()"""
        self.reject(switch,personal)
        self.c.execute("""UPDATE billing_subscriptions SET renewal_status='scheduled_change',
          scheduled_product_id=%s,scheduled_effective_at=access_until""",(personal,))
        self.reject(switch,personal)
        self.c.execute("UPDATE billing_subscriptions SET scheduled_effective_at=now()")
        self.reject(switch,personal)
        self.c.execute("UPDATE billing_subscriptions SET scheduled_effective_at=now(), access_until=now()")
        self.c.execute(switch,(personal,))
        self.assertIsNone(self.one('SELECT family_id FROM billing_subscriptions'))

    def test_period_race(self):
        sub=self.subscription()
        query="""INSERT INTO billing_periods(subscription_id,period_number,starts_at,ends_at,
             capacity,status,opening_transaction_id)
             VALUES(%s,%s,now(),now()+interval '1 month',3,'closed',%s)"""
        barrier=Barrier(2)

        def contender(args):
            with self.pg.connect(DSN,autocommit=True) as c:
                c.execute("SET ROLE service_role; SET statement_timeout='5s'")
                barrier.wait(timeout=5)
                try:
                    c.execute(query,args)
                    return True
                except self.pg.errors.CheckViolation:
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(contender,[(sub,i,self.transaction(sub)) for i in (1,2)])),[False,True])
