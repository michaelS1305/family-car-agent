"""Offline contract/failure tests plus opt-in network-isolated PostgreSQL 17 tests."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import chat_ads as ads


class AdUnitTests(unittest.TestCase):
    def test_no_family_not_entitled_no_age_inference(self):
        self.assertFalse(ads.ads_allowed(SimpleNamespace(family_id=None)))
        self.assertTrue(ads.ads_allowed(SimpleNamespace(family_id=1)))

    def test_failures_do_not_escape_or_leak(self):
        pool=Mock();pool.connection.side_effect=RuntimeError('password PRIVATE chat text')
        user=SimpleNamespace(user_id=1,family_id=1)
        with patch.dict(os.environ,{'FCA_ENVIRONMENT':'development'},clear=True), self.assertLogs('fca.chat.ads') as logs:
            self.assertEqual(ads.policy_status(pool,user)['mode'],'off')
            self.assertEqual(ads.claim(pool,user,uuid4(),datetime.now(timezone.utc))['status'],'unavailable')
            ads.synchronize(pool,user)
            ads.stamp_completed(pool,user,1)
        self.assertNotIn('PRIVATE',' '.join(logs.output))
        self.assertNotIn('password',' '.join(logs.output))

    def test_missing_conflicting_environment_fails_closed(self):
        for env in ({},{'FCA_ENVIRONMENT':'prod'}, {'FCA_ENVIRONMENT':'production','NATIVE_PUSH_ENVIRONMENT':'dev'}):
            pool=Mock()
            with patch.dict(os.environ,env,clear=True):
                self.assertEqual(ads.policy_status(pool,SimpleNamespace())['mode'],'off')
            pool.connection.assert_not_called()

    def test_api_validation_and_no_store(self):
        import sys
        import types
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from auth_service import get_current_user
        from chat_ads_api import router
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_current_user]=lambda: SimpleNamespace(user_id=1,family_id=1)
        db=types.ModuleType('database');db.pool=Mock()
        with patch.dict(sys.modules,{'database':db}),patch.object(ads,'policy_status',return_value={'mode':'off'}),patch.object(ads,'claim',return_value={'status':'not_due'}) as call:
            client=TestClient(app)
            self.assertEqual(client.get('/api/chat/ads/policy').headers['cache-control'],'no-store')
            url=f'/api/chat/ads/opportunities/{uuid4()}/claim'
            for body in ({},{'session_started_at':'2026-12-06T01:00:00'}, {'session_started_at':datetime.now(timezone.utc).isoformat(),'user_id':2}):
                self.assertEqual(client.post(url,json=body).status_code,422)
            call.assert_not_called()
            reply=client.post(url,json={'session_started_at':datetime.now(timezone.utc).isoformat()})
            self.assertEqual(reply.status_code,200)
            self.assertEqual(reply.headers['cache-control'],'no-store')
        app.dependency_overrides.clear()
        self.assertEqual(client.get('/api/chat/ads/policy').status_code,401)


@unittest.skipUnless(os.getenv('FCA_ADS_SYNTHETIC')=='1','Explicit isolated PostgreSQL opt-in required')
class AdPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.pg=psycopg
        # Fixed synthetic DB, only loopback in a network-none container namespace.
        cls.dsn='postgresql://micha@127.0.0.1:5432/fca_ads_synthetic'
        cls.conn=psycopg.connect(cls.dsn,autocommit=True)
        assert cls.conn.execute("SELECT current_database(),current_setting('server_version_num')::int/10000").fetchone()==('fca_ads_synthetic',17)
        if cls.conn.execute("SELECT to_regclass('public.chat_requests')").fetchone()[0]:
            raise RuntimeError('Fresh synthetic database required')
        cls.conn.execute('''CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role BYPASSRLS;
            CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY);
            CREATE TABLE users(id serial PRIMARY KEY,auth_user_id uuid REFERENCES auth.users,family_id int);
            CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);
            CREATE TABLE chat_requests(id bigserial PRIMARY KEY,request_id uuid NOT NULL,
              user_id int REFERENCES users ON DELETE RESTRICT,family_id int,status text,
              original_message text,final_response jsonb,created_at timestamptz DEFAULT clock_timestamp(),
              completed_at timestamptz,content_removed_at timestamptz,updated_at timestamptz,
              lease_token uuid,lease_expires_at timestamptz,UNIQUE(user_id,request_id));
            CREATE TABLE conversation_messages(id bigserial PRIMARY KEY,user_id int,role text,content text,
              created_at text,chat_request_id bigint REFERENCES chat_requests);
            GRANT USAGE ON SCHEMA public TO anon,authenticated,service_role;
            GRANT USAGE ON SCHEMA auth TO service_role;
            GRANT SELECT ON auth.users,account_deletion_jobs TO service_role;
            GRANT SELECT,INSERT,UPDATE,DELETE ON users,chat_requests TO service_role;
            ALTER DEFAULT PRIVILEGES GRANT ALL ON TABLES TO anon,authenticated;''')
        cls.migration=(Path(__file__).parents[2]/'supabase/manual_migrations/2026120601_chat_ads.sql').read_text()
        # Test exact migration rollback, including its schema additions.
        cls.conn.execute('CREATE TABLE ad_user_state(conflict int)')
        with unittest.TestCase().assertRaises(psycopg.errors.DuplicateTable):cls.conn.execute(cls.migration)
        cls.conn.execute('ROLLBACK; DROP TABLE ad_user_state')
        assert cls.conn.execute("SELECT to_regclass('ad_policies')").fetchone()[0] is None
        cls.conn.execute(cls.migration)
        class Pool:
            @contextmanager
            def connection(self,timeout=1):
                with psycopg.connect(cls.dsn) as conn:yield conn
        cls.pool=Pool()

    @classmethod
    def tearDownClass(cls):cls.conn.close()

    def setUp(self):
        self.env=patch.dict(os.environ,{'FCA_ENVIRONMENT':'development'},clear=True);self.env.start();self.addCleanup(self.env.stop)
        self.conn.execute('TRUNCATE chat_requests,ad_user_state,users,auth.users,account_deletion_jobs RESTART IDENTITY CASCADE')
        # Each test starts with fresh disabled policies, not a timed transition.
        self.conn.execute("DELETE FROM ad_policies; INSERT INTO ad_policies(environment) VALUES('development'),('production')")
        identity=uuid4();self.conn.execute('INSERT INTO auth.users VALUES(%s)',(identity,))
        uid=self.conn.execute('INSERT INTO users(auth_user_id,family_id) VALUES(%s,10) RETURNING id',(identity,)).fetchone()[0]
        self.user=SimpleNamespace(user_id=uid,family_id=10)
        self.session=datetime.now(timezone.utc)

    def activate(self,frequency=2,mode='test',env='development'):
        # Match the existing ad SQL budget. Schedule beyond that entire budget,
        # not 1ms after expression evaluation (which can expire inside a trigger).
        # A slow UPDATE fails normally; it is never retried or given more time.
        with self.conn.transaction():
            self.conn.execute("SET LOCAL statement_timeout='500ms'")
            effective = self.conn.execute("""UPDATE ad_policies SET mode=%s,frequency=%s,
                version=version+1,effective_at=statement_timestamp()+interval '1 second'
                WHERE environment=%s RETURNING effective_at""",(mode,frequency,env)).fetchone()[0]
        # Wait for the actual server deadline, rather than assuming a 3ms sleep
        # made the policy active. No transaction/row lock from UPDATE is retained.
        self.conn.execute('SELECT pg_sleep(GREATEST(0,extract(epoch FROM (%s-clock_timestamp()))))', (effective,))
        self.assertTrue(self.conn.execute('SELECT clock_timestamp()>=%s', (effective,)).fetchone()[0])

    def complete(self,eligible=True,response=None,age=0):
        key=uuid4()
        with self.pool.connection() as conn:
            rid=conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,status,original_message,
                final_response,created_at,completed_at) VALUES(%s,%s,%s,'completed','synthetic',%s::jsonb,
                clock_timestamp()-(%s*interval '1 second'),clock_timestamp()) RETURNING id''',
                (key,self.user.user_id,self.user.family_id,response or '{"assistant_message":{"content":"synthetic"}}',age)).fetchone()[0]
            if eligible:ads.stamp_completed(conn,self.user,rid)
        return key

    def claim(self,key):return ads.claim(self.pool,self.user,key,self.session)

    def test_activation_survives_delay_before_policy_guard(self):
        # Deterministically reproduce the old 1ms fixture race without changing
        # the real migration guard, its clock, or the product code.
        self.conn.execute("CREATE FUNCTION delay_policy_fixture() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(0.01); RETURN NEW; END $$")
        self.conn.execute('CREATE TRIGGER aaa_fixture_delay BEFORE UPDATE ON ad_policies FOR EACH ROW EXECUTE FUNCTION delay_policy_fixture()')
        try:
            with self.assertRaises(self.pg.errors.RaiseException):
                self.conn.execute("UPDATE ad_policies SET version=version+1,effective_at=clock_timestamp()+interval '1 millisecond' WHERE environment='development'")
            self.activate()
            self.assertEqual(ads.policy_status(self.pool,self.user)['mode'], 'test')
        finally:
            self.conn.execute('DROP TRIGGER aaa_fixture_delay ON ad_policies; DROP FUNCTION delay_policy_fixture()')

    def test_off_missing_policy_no_backfill(self):
        old=self.complete();self.activate();ads.synchronize(self.pool,self.user)
        self.assertEqual(self.claim(old)['status'],'not_due')
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state').fetchone()[0],0)
        self.conn.execute("DELETE FROM ad_user_state;DELETE FROM ad_policies WHERE environment='development'")
        self.assertEqual(ads.policy_status(self.pool,self.user)['mode'],'off')
        self.conn.execute("INSERT INTO ad_policies(environment) VALUES('development')")

    def test_two_messages_once_and_concurrent_claim(self):
        self.activate();first=self.complete();second=self.complete()
        self.assertEqual(self.claim(first)['status'],'not_due')
        with ThreadPoolExecutor(max_workers=8) as ex:results=list(ex.map(lambda _:self.claim(second),range(8)))
        self.assertEqual(sum(r['status']=='granted' for r in results),1)
        self.assertTrue(all(r['status'] in ('granted','already_consumed') for r in results))
        grant=next(r for r in results if r['status']=='granted')
        self.assertLessEqual(datetime.fromisoformat(grant['expires_at'])-datetime.fromisoformat(grant['server_time']),timedelta(minutes=5))
        ads.synchronize(self.pool,self.user)
        self.assertEqual(self.conn.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(2,0))

    def test_concurrent_sync_and_retry_no_duplicate(self):
        self.activate()
        keys=[self.complete() for _ in range(20)]
        with ThreadPoolExecutor(max_workers=6) as ex:list(ex.map(lambda _:ads.synchronize(self.pool,self.user),range(6)))
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state').fetchone()[0],20)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_requests WHERE ad_opportunity_id IS NOT NULL').fetchone()[0],10)
        with self.pool.connection() as conn:
            for rid, in conn.execute('SELECT id FROM chat_requests').fetchall():ads.stamp_completed(conn,self.user,rid)
        ads.synchronize(self.pool,self.user)
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state').fetchone()[0],20)

    def test_decisions_errors_legacy_and_receipts_excluded(self):
        self.activate()
        for response in ('{"action_result":{}}','{"recovery_receipt":"completed"}'):
            self.complete(response=response)
        self.complete(eligible=False)
        self.complete(age=60)
        ads.synchronize(self.pool,self.user)
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state').fetchone()[0],0)

    def test_version_reset_and_kill_switch(self):
        self.activate();self.complete();ads.synchronize(self.pool,self.user)
        self.activate();a=self.complete();b=self.complete()
        self.assertEqual(self.claim(a)['status'],'not_due')
        self.assertEqual(self.claim(b)['status'],'granted')
        self.activate(mode='off')
        self.assertEqual(self.claim(b)['status'],'disabled')
        self.complete();self.activate()
        self.assertEqual(self.claim(self.complete())['status'],'not_due')

    def test_pending_old_version_never_earns_new_opportunity(self):
        self.activate();self.complete();self.complete()
        self.activate();new=self.complete()
        self.assertEqual(self.claim(new)['status'],'not_due')
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state').fetchone()[0],3)

    def test_wrong_family_environment_user_and_future_session(self):
        self.activate(frequency=1);key=self.complete()
        other=SimpleNamespace(user_id=self.user.user_id,family_id=11)
        self.assertEqual(ads.claim(self.pool,other,key,self.session)['status'],'not_due')
        other=SimpleNamespace(user_id=999,family_id=10)
        self.assertEqual(ads.claim(self.pool,other,key,self.session)['status'],'unavailable')
        with patch.dict(os.environ,{'FCA_ENVIRONMENT':'production'}):self.assertEqual(self.claim(key)['status'],'disabled')
        self.assertEqual(ads.claim(self.pool,self.user,key,datetime.now(timezone.utc)+timedelta(days=1))['status'],'expired')
        self.assertEqual(ads.claim(self.pool,self.user,key,datetime.now(timezone.utc))['status'],'expired')
        self.assertEqual(self.claim(key)['status'],'granted')

    def test_expiry_and_retention_keep_tombstone(self):
        self.activate(frequency=1);key=self.complete();self.assertEqual(self.claim(key)['status'],'granted')
        self.conn.execute("UPDATE chat_requests SET original_message=NULL,final_response='{}',content_removed_at=now()")
        ads.synchronize(self.pool,self.user)
        self.assertEqual(self.claim(key)['status'],'already_consumed')
        key=self.complete();self.conn.execute("UPDATE chat_requests SET completed_at=clock_timestamp()-interval '301 seconds' WHERE request_id=%s",(key,))
        self.assertEqual(self.claim(key)['status'],'expired')

    def test_account_deletion_cascades_state(self):
        self.activate();self.complete();ads.synchronize(self.pool,self.user)
        self.conn.execute('DELETE FROM chat_requests;DELETE FROM users')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ad_user_state').fetchone()[0],0)
        self.assertEqual(ads.policy_status(self.pool,self.user)['status'],'unavailable')

    def test_counter_failure_rolls_back_then_recovers(self):
        self.activate();self.complete();key=self.complete()
        self.conn.execute("CREATE FUNCTION synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic';END $$;CREATE TRIGGER synthetic_fail BEFORE UPDATE ON ad_user_state FOR EACH ROW EXECUTE FUNCTION synthetic_fail()")
        try:
            self.assertEqual(self.claim(key)['status'],'unavailable')
            self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_requests WHERE ad_counted').fetchone()[0],0)
            self.assertEqual(self.conn.execute("SELECT count(*) FROM chat_requests WHERE status='completed'").fetchone()[0],2)
        finally:self.conn.execute('DROP TRIGGER synthetic_fail ON ad_user_state;DROP FUNCTION synthetic_fail()')
        self.assertEqual(self.claim(key)['status'],'granted')

    def test_stamp_failure_savepoint_preserves_answer(self):
        self.activate()
        self.conn.execute("CREATE FUNCTION synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic';END $$;CREATE TRIGGER synthetic_fail BEFORE UPDATE ON chat_requests FOR EACH ROW EXECUTE FUNCTION synthetic_fail()")
        try:key=self.complete()
        finally:self.conn.execute('DROP TRIGGER synthetic_fail ON chat_requests;DROP FUNCTION synthetic_fail()')
        self.assertEqual(self.conn.execute('SELECT status FROM chat_requests WHERE request_id=%s',(key,)).fetchone()[0],'completed')
        self.assertEqual(self.claim(key)['status'],'not_due')

    def test_constraints_permissions_and_policy_guard(self):
        for role in ('anon','authenticated'):
            for table in ('ad_policies','ad_user_state'):
                self.assertFalse(self.conn.execute('SELECT has_table_privilege(%s,%s,\'SELECT\')',(role,table)).fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM pg_class WHERE relname IN ('ad_policies','ad_user_state') AND relrowsecurity").fetchone()[0],2)
        for sql in ("UPDATE ad_policies SET mode='test'", "UPDATE ad_policies SET version=version+1,effective_at=clock_timestamp()+interval '1 second',permit_seconds=301"):
            with self.assertRaises(self.pg.Error):self.conn.execute(sql)
        self.activate();self.assertEqual(ads.policy_status(self.pool,self.user)['mode'],'test')

    def test_finalization_integration_and_failed_counter_preserve_reply(self):
        from test_chat_service import load_chat_service
        from deletion_gate import require_user
        chat=load_chat_service();chat.pool=self.pool;chat.require_user=require_user
        self.activate(frequency=1)
        key=uuid4();token=uuid4()
        rid=self.conn.execute("""INSERT INTO chat_requests(request_id,user_id,family_id,status,lease_token,lease_expires_at)
            VALUES(%s,%s,10,'processing',%s,clock_timestamp()+interval '2 minutes') RETURNING id""",
            (key,self.user.user_id,token)).fetchone()[0]
        response=chat._response(key,'synthetic answer')
        self.conn.execute("CREATE FUNCTION synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic';END $$;CREATE TRIGGER synthetic_fail BEFORE UPDATE ON ad_user_state FOR EACH ROW EXECUTE FUNCTION synthetic_fail()")
        try:self.assertEqual(chat._finalize_request(rid,token,self.user,response,ad_eligible=True),response)
        finally:self.conn.execute('DROP TRIGGER synthetic_fail ON ad_user_state;DROP FUNCTION synthetic_fail()')
        self.assertEqual(self.conn.execute('SELECT status,ad_counted FROM chat_requests WHERE id=%s',(rid,)).fetchone(),('completed',False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM conversation_messages WHERE chat_request_id=%s',(rid,)).fetchone()[0],1)
        self.assertEqual(self.claim(key)['status'],'granted')
        with self.assertRaises(chat.ChatLeaseLostError):chat._finalize_request(rid,token,self.user,response,ad_eligible=True)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM conversation_messages WHERE chat_request_id=%s',(rid,)).fetchone()[0],1)

    def finalization_probe(self):
        from test_chat_service import load_chat_service
        from deletion_gate import require_user
        chat = load_chat_service()
        chat.pool, chat.require_user = self.pool, require_user
        key, token = uuid4(), uuid4()
        rid = self.conn.execute("""INSERT INTO chat_requests(request_id,user_id,family_id,status,lease_token,lease_expires_at)
            VALUES(%s,%s,10,'processing',%s,clock_timestamp()+interval '2 minutes') RETURNING id""",
            (key, self.user.user_id, token)).fetchone()[0]
        return chat, rid, token, chat._response(key, 'synthetic')

    def test_finalization_root_transaction_keeps_optional_ads_savepoint(self):
        self.activate()
        chat, rid, token, response = self.finalization_probe()
        original = self.pg.Connection.transaction
        states = []
        def transaction(conn, *args, **kwargs):
            states.append(conn.info.transaction_status)
            return original(conn, *args, **kwargs)
        with patch.object(self.pg.Connection, 'transaction', transaction):
            self.assertEqual(chat._finalize_request(rid, token, self.user, response, ad_eligible=True), response)
        self.assertEqual(states, [self.pg.pq.TransactionStatus.IDLE, self.pg.pq.TransactionStatus.INTRANS])

    def test_optional_stamp_sql_failure_does_not_rollback_answer(self):
        self.activate()
        chat, rid, token, response = self.finalization_probe()
        self.conn.execute("CREATE FUNCTION fail_stamp() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic'; END $$")
        self.conn.execute('CREATE TRIGGER fail_stamp BEFORE UPDATE OF ad_environment ON chat_requests FOR EACH ROW EXECUTE FUNCTION fail_stamp()')
        try:
            self.assertEqual(chat._finalize_request(rid, token, self.user, response, ad_eligible=True), response)
        finally:
            self.conn.execute('DROP TRIGGER fail_stamp ON chat_requests; DROP FUNCTION fail_stamp()')
        self.assertEqual(self.conn.execute('SELECT status,ad_counted FROM chat_requests WHERE id=%s', (rid,)).fetchone(), ('completed', False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM conversation_messages WHERE chat_request_id=%s', (rid,)).fetchone()[0], 1)

    def test_finalization_commit_failure_preserves_processing_and_no_answer(self):
        chat, rid, token, response = self.finalization_probe()
        self.conn.execute("CREATE FUNCTION fail_answer_commit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic'; END $$")
        self.conn.execute('CREATE CONSTRAINT TRIGGER fail_answer_commit AFTER INSERT ON conversation_messages DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_answer_commit()')
        try:
            with self.assertRaises(self.pg.Error):
                chat._finalize_request(rid, token, self.user, response, ad_eligible=True)
        finally:
            self.conn.execute('DROP TRIGGER fail_answer_commit ON conversation_messages; DROP FUNCTION fail_answer_commit()')
        self.assertEqual(self.conn.execute('SELECT status FROM chat_requests WHERE id=%s', (rid,)).fetchone()[0], 'processing')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM conversation_messages WHERE chat_request_id=%s', (rid,)).fetchone()[0], 0)

    def test_lost_commit_ack_keeps_one_answer_and_one_ad_count(self):
        self.activate(frequency=1)
        chat, rid, token, response = self.finalization_probe()
        original_pool = self.pool
        pg = self.pg
        class LostAcknowledgement:
            @contextmanager
            def connection(self):
                with original_pool.connection() as conn:
                    yield conn
                raise pg.OperationalError('Synthetic lost acknowledgement after commit')
        chat.pool = LostAcknowledgement()
        with self.assertRaises(self.pg.OperationalError):
            chat._finalize_request(rid, token, self.user, response, ad_eligible=True)
        self.assertEqual(self.conn.execute('SELECT final_response FROM chat_requests WHERE id=%s', (rid,)).fetchone()[0], response)
        chat.pool = original_pool
        with self.assertRaises(chat.ChatLeaseLostError):
            chat._finalize_request(rid, token, self.user, response, ad_eligible=True)
        ads.synchronize(self.pool, self.user)
        ads.synchronize(self.pool, self.user)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM conversation_messages WHERE chat_request_id=%s', (rid,)).fetchone()[0], 1)
        self.assertEqual(self.conn.execute('SELECT completed_count FROM ad_user_state WHERE user_id=%s', (self.user.user_id,)).fetchone()[0], 1)

    def test_timeout_is_bounded_and_future_policy_is_off(self):
        self.activate();self.complete();key=self.complete()
        ads.synchronize(self.pool,self.user)
        with self.pool.connection() as blocker:
            blocker.execute('SELECT * FROM ad_user_state FOR UPDATE')
            self.assertEqual(self.claim(key)['status'],'unavailable')
        self.assertEqual(self.claim(key)['status'],'granted')
        self.conn.execute("UPDATE ad_policies SET version=version+1,effective_at=clock_timestamp()+interval '1 day' WHERE environment='development'")
        self.assertFalse(ads.policy_status(self.pool,self.user)['ads_allowed'])
        self.assertEqual(self.claim(key)['status'],'disabled')

    def test_service_role_can_operate_rls_tables_clients_cannot(self):
        self.activate(frequency=1);key=self.complete();pg=self.pg;dsn=self.dsn
        class ServicePool:
            @contextmanager
            def connection(self,timeout=1):
                with pg.connect(dsn) as conn:
                    conn.execute('SET LOCAL ROLE service_role')
                    yield conn
        self.assertEqual(ads.claim(ServicePool(),self.user,key,self.session)['status'],'granted')
        for role in ('anon','authenticated'):
            with self.pool.connection() as conn:
                conn.execute('SET LOCAL ROLE '+role)
                with self.assertRaises(pg.errors.InsufficientPrivilege):conn.execute('SELECT * FROM ad_user_state')

    def test_active_environment_counters_are_independent(self):
        self.activate(frequency=1);self.activate(frequency=2,env='production')
        dev=self.complete()
        with patch.dict(os.environ,{'FCA_ENVIRONMENT':'production'}):
            prod=self.complete()
            self.assertEqual(self.claim(prod)['status'],'not_due')
            self.assertEqual(self.claim(dev)['status'],'not_due')
        self.assertEqual(self.claim(dev)['status'],'granted')
        self.assertEqual(self.conn.execute('SELECT environment,completed_count,cycle_count FROM ad_user_state ORDER BY environment').fetchall(),
                         [('development',1,0),('production',1,1)])

    def test_failed_claim_write_never_returns_permit(self):
        self.activate(frequency=1);key=self.complete();ads.synchronize(self.pool,self.user)
        self.conn.execute("CREATE FUNCTION synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic';END $$;CREATE TRIGGER synthetic_fail BEFORE UPDATE OF ad_claimed_at ON chat_requests FOR EACH ROW EXECUTE FUNCTION synthetic_fail()")
        try:
            self.assertEqual(self.claim(key)['status'],'unavailable')
            self.assertIsNone(self.conn.execute('SELECT ad_claimed_at FROM chat_requests WHERE request_id=%s',(key,)).fetchone()[0])
        finally:self.conn.execute('DROP TRIGGER synthetic_fail ON chat_requests;DROP FUNCTION synthetic_fail()')
        # No automatic retry exists. A later explicit duplicate is still atomic.
        self.assertEqual(self.claim(key)['status'],'granted')
        self.assertEqual(self.claim(key)['status'],'already_consumed')

    def test_model_error_does_not_advance_counter_through_real_finalization(self):
        from test_chat_service import load_chat_service
        from test_agent_ad_eligibility import interpreted, process_answer
        from deletion_gate import require_user
        self.activate(frequency=2)
        first=self.complete();ads.synchronize(self.pool,self.user)
        self.assertEqual(self.claim(first)['status'],'not_due')
        for name,args in (('vehicles',{'vehicle':123}),
                          ('create_reservation',{'date':{'offset_days':1}})):
            answer=interpreted(name,args)
            chat=load_chat_service();chat.require_user=require_user
            key=uuid4()
            rid=self.conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,status,
                lease_token,lease_expires_at) VALUES(%s,%s,10,'processing',%s,
                clock_timestamp()+interval '2 minutes') RETURNING id''',
                (key,self.user.user_id,uuid4())).fetchone()[0]
            original_finalize=chat._finalize_request
            def finalize(request_id,token,user,response,**kwargs):
                # Admission is mocked; retain the real lease fencing at finalization.
                self.conn.execute('UPDATE chat_requests SET lease_token=%s WHERE id=%s',(token,request_id))
                with patch.object(chat,'pool',self.pool):
                    return original_finalize(request_id,token,user,response,**kwargs)
            response=process_answer(chat,self.user,key,rid,answer,finalize)
            self.assertEqual(response['assistant_message']['content'],str(answer))
            self.assertEqual(self.conn.execute('SELECT status,ad_environment,ad_counted,ad_opportunity_id FROM chat_requests WHERE id=%s',(rid,)).fetchone(),
                             ('completed',None,False,None))
            for _ in range(2):
                ads.synchronize(self.pool,self.user)
                self.assertEqual(self.claim(key)['status'],'not_due')
                self.assertEqual(self.conn.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(1,1))
        # The next valid answer earns the second-message opportunity, exactly once.
        key=self.complete();self.assertEqual(self.claim(key)['status'],'granted')
        self.assertEqual(self.claim(key)['status'],'already_consumed')
        self.assertEqual(self.conn.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(2,0))


if __name__=='__main__':unittest.main()
