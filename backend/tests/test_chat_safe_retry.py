"""Opt-in disposable PostgreSQL 17; never accepts a live DSN."""
import os
import sys
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import ai_consent
import chat_safe_retry as retry
from chat_recovery import digest, PROTOCOL


class SafeRetryContractTests(unittest.TestCase):
    def test_command_is_explicit_bounded_and_no_identity_override(self):
        from models import ChatRequest
        from pydantic import ValidationError
        base={'request_id':str(uuid4()),'message':'4','agent_protocol':'agent-proposals-v1'}
        self.assertIsNone(ChatRequest(**base).retry_failed_attempt)
        for attempt in (1,2):self.assertEqual(ChatRequest(**base,retry_failed_attempt=attempt).retry_failed_attempt,attempt)
        for value in (0,3,True,'1'):
            with self.assertRaises(ValidationError):ChatRequest(**base,retry_failed_attempt=value)
        with self.assertRaises(ValidationError):ChatRequest(**base,retry_failed_attempt=1,user_id=2)


@unittest.skipUnless(os.getenv('FCA_SAFE_RETRY_SYNTHETIC')=='1','Isolated PostgreSQL opt-in required')
class SafeRetryPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.pg=psycopg
        cls.dsn='postgresql://postgres@127.0.0.1:5432/fca_safe_retry_synthetic'
        cls.conn=psycopg.connect(cls.dsn,autocommit=True)
        assert cls.conn.execute("SELECT current_database(),current_setting('server_version_num')::int/10000").fetchone()==('fca_safe_retry_synthetic',17)
        if cls.conn.execute("SELECT to_regclass('public.chat_requests')").fetchone()[0]:raise RuntimeError('Fresh database required')
        cls.conn.execute('''CREATE TABLE chat_requests(id bigserial PRIMARY KEY,request_id uuid,user_id int,family_id int,
            status text,original_message text,request_fingerprint bytea,created_at timestamptz DEFAULT clock_timestamp(),
            retry_until timestamptz DEFAULT clock_timestamp()+interval '1 hour',client_started_at timestamptz,content_removed_at timestamptz,
            processing_attempts smallint DEFAULT 1 CHECK(processing_attempts BETWEEN 1 AND 3),
            final_response jsonb,error_payload jsonb,error_http_status smallint,completed_at timestamptz,
            lease_token uuid,lease_expires_at timestamptz,updated_at timestamptz,
            ad_environment text,ad_policy_version bigint,ad_opportunity_id uuid,ad_counted boolean DEFAULT false,UNIQUE(user_id,request_id));
            CREATE TABLE ad_user_state(environment text,user_id int,policy_version bigint,completed_count bigint DEFAULT 0,cycle_count int DEFAULT 0,PRIMARY KEY(environment,user_id));
            CREATE TABLE chat_context(user_id int,family_id int,revision bigint,PRIMARY KEY(user_id,family_id));
            CREATE TABLE chat_tool_actions(chat_request_id bigint,status text);
            CREATE TABLE chat_action_proposals(origin_request_id bigint);
            CREATE TABLE ai_provider_calls(chat_request_id bigint,environment text,user_id int,state text,quota_day date,quota_month date);
            CREATE TABLE ai_call_permits(chat_request_id bigint,attempt_token uuid,expires_at timestamptz);''')
        for role in ('anon','authenticated','service_role'):
            if not cls.conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                cls.conn.execute('CREATE ROLE '+role+(' BYPASSRLS' if role=='service_role' else ''))
        cls.conn.execute('''CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY);
            CREATE TABLE users(id int PRIMARY KEY,auth_user_id uuid REFERENCES auth.users);
            CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);''')
        root=Path(__file__).parents[2]
        cls.conn.execute((root/'supabase/manual_migrations/2026120901_ai_consent.sql').read_text())
        baseline=(root/'supabase/schema_baseline/current_schema.sql').read_text()
        cls.conn.execute(next(x for x in baseline.splitlines() if 'ADD CONSTRAINT "chat_requests_state_check"' in x))
        recovery=(root/'supabase/manual_migrations/2026120501_chat_history_recovery.sql').read_text()
        cls.conn.execute(recovery[recovery.index('CREATE FUNCTION public.chat_request_fingerprint()'):recovery.index('CREATE INDEX chat_request_retention_idx')])
        import re
        pre,post=re.findall(r'```sql\n(.*?)\n```',(root/'backend/CHAT_SAFE_RETRY.md').read_text(),re.S)
        before=cls.conn.execute(pre).fetchone()[0]
        assert before['missing_objects']==[] and not before['safe_retry_column_exists']
        cls.conn.execute("INSERT INTO chat_requests(user_id,family_id,request_id,status,original_message,error_payload,error_http_status,completed_at) VALUES(1,2,%s,'failed','legacy','{}',502,clock_timestamp())",(uuid4(),))
        cls.conn.execute((root/'supabase/manual_migrations/2026120701_chat_safe_retry.sql').read_text())
        after=cls.conn.execute(post).fetchone()[0]
        assert after['metadata_rows']==0 and after['request_count']==1
        assert after['column']=={'type':'jsonb','nullable':'YES','default':None} and after['constraint']['validated']
        assert cls.conn.execute(pre).fetchone()[0]['security']==before['security']
        class Pool:
            @contextmanager
            def connection(self):
                with psycopg.connect(cls.dsn) as conn:yield conn
        cls.pool=Pool()
        from tests.test_chat_service import load_chat_service
        service=load_chat_service()
        cls.stub=types.ModuleType('chat_service')
        cls.stub.ChatError=service.ChatError
        cls.stub._active_attempts=service._active_attempts
        cls.stub._consent_required=service._consent_required

    @classmethod
    def tearDownClass(cls):cls.conn.close()

    def setUp(self):
        self.conn.execute('TRUNCATE chat_requests,chat_context,chat_tool_actions,chat_action_proposals,ai_provider_calls,ai_call_permits,ad_user_state RESTART IDENTITY')
        self.conn.execute('TRUNCATE auth.users,users,account_deletion_jobs CASCADE')
        self.auth=uuid4()
        self.conn.execute('INSERT INTO auth.users VALUES(%s)',(self.auth,))
        self.conn.execute('INSERT INTO users VALUES(1,%s)',(self.auth,))
        ai_consent.change(self.pool,self.auth,SimpleNamespace(state='granted',notice_version=ai_consent.VERSION,
            expected_revision=0,operation_id=uuid4()))
        self.user=SimpleNamespace(user_id=1,family_id=2)
        self.key=uuid4()
        self.conn.execute('INSERT INTO chat_context VALUES(1,2,7)')
        self.rid=self.conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,status,original_message,request_fingerprint,
            error_payload,error_http_status,completed_at) VALUES(%s,1,2,'failed','4',%s,'{}',502,clock_timestamp()) RETURNING id''',
            (self.key,digest('4'))).fetchone()[0]
        self.patcher=patch.dict(sys.modules,{'chat_service':self.stub});self.patcher.start();self.addCleanup(self.patcher.stop)

    def grant(self):retry.record(self.conn,self.rid,7)
    def claim(self,attempt=1,text='4'):
        with self.pool.connection() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(1178686275,1))
            return retry.claim(conn,self.user,self.key,text,attempt,uuid4(),PROTOCOL)

    def test_revoked_consent_blocks_retry_without_consumption(self):
        self.grant()
        ai_consent.change(self.pool,self.auth,SimpleNamespace(state='revoked',notice_version=ai_consent.VERSION,
            expected_revision=1,operation_id=uuid4()))
        with self.assertRaises(self.stub.ChatError) as error:self.claim()
        self.assertEqual(error.exception.code,'AI_CONSENT_REQUIRED')
        self.assertEqual(self.conn.execute('SELECT status,processing_attempts,ad_counted FROM chat_requests WHERE id=%s',
            (self.rid,)).fetchone(),('failed',1,False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)

    def test_legacy_and_constraints(self):
        self.assertIsNone(retry.offer(self.conn,self.user,self.rid))
        with self.assertRaises(self.stub.ChatError):self.claim()
        with self.assertRaises(self.pg.errors.CheckViolation):
            self.conn.execute("UPDATE chat_requests SET safe_retry_metadata='{}'")
        self.grant();self.assertEqual(retry.offer(self.conn,self.user,self.rid)['attempt'],1)

    def test_two_devices_lost_response_and_failure_again(self):
        self.grant()
        with ThreadPoolExecutor(2) as workers: results=list(workers.map(lambda _:self.claim(),range(2)))
        self.assertEqual(sum(x is not None for x in results),1)
        self.assertEqual(self.conn.execute('SELECT processing_attempts,status FROM chat_requests').fetchone(),(2,'processing'))
        self.assertIsNone(self.claim())
        self.conn.execute("UPDATE chat_requests SET status='failed',error_payload='{}',error_http_status=502,completed_at=clock_timestamp()")
        self.grant()
        with self.assertRaises(self.stub.ChatError) as repeated:self.claim()
        self.assertEqual(repeated.exception.safe_retry_offer['attempt'],2)
        self.assertEqual(retry.offer(self.conn,self.user,self.rid)['attempt'],2)
        self.claim(2)
        self.conn.execute("UPDATE chat_requests SET status='failed',error_payload='{}',error_http_status=502,completed_at=clock_timestamp()")
        self.grant();self.assertIsNone(retry.offer(self.conn,self.user,self.rid))
        with self.assertRaises(self.stub.ChatError) as exhausted:self.claim(2)
        self.assertIsNone(exhausted.exception.safe_retry_offer)
        self.assertEqual(self.conn.execute('SELECT processing_attempts FROM chat_requests').fetchone()[0],3)

    def test_rollback_and_identity(self):
        self.grant()
        with self.assertRaises(RuntimeError):
            with self.pool.connection() as conn:
                retry.claim(conn,self.user,self.key,'4',1,uuid4(),PROTOCOL)
                raise RuntimeError('synthetic rollback')
        self.assertEqual(retry.offer(self.conn,self.user,self.rid)['attempt'],1)
        with self.assertRaises(self.stub.ChatError):self.claim(text='5')
        self.assertIsNone(retry.offer(self.conn,SimpleNamespace(user_id=2,family_id=2),self.rid))

    def test_expiry_context_actions_proposals_provider_permit(self):
        self.grant()
        for sql in ('UPDATE chat_context SET revision=8',
                    "INSERT INTO chat_tool_actions VALUES(1,'completed')",
                    'INSERT INTO chat_action_proposals VALUES(1)',
                    "INSERT INTO ai_provider_calls(chat_request_id,state) VALUES(1,'unknown')",
                    'INSERT INTO ai_call_permits(chat_request_id) VALUES(1)'):
            with self.subTest(sql=sql):
                self.conn.execute('BEGIN');self.conn.execute(sql)
                self.assertIsNone(retry.offer(self.conn,self.user,self.rid));self.conn.execute('ROLLBACK')
        self.claim();retry.check_context(self.pool,self.user,self.rid,7)
        with self.assertRaises(self.stub.ChatError):retry.check_context(self.pool,self.user,self.rid,8)

    def test_original_window_is_immutable_and_expired_request_denied(self):
        self.grant()
        with self.assertRaises(self.pg.errors.RaiseException):
            self.conn.execute("UPDATE chat_requests SET retry_until=retry_until+interval '1 hour'")
        with self.assertRaises(self.pg.errors.RaiseException):
            self.conn.execute("UPDATE chat_requests SET request_fingerprint=decode(repeat('ab',32),'hex')")
        key=uuid4()
        rid=self.conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,status,original_message,created_at,
            error_payload,error_http_status,completed_at) VALUES(%s,1,2,'failed','4',clock_timestamp()-interval '2 hours','{}',502,clock_timestamp()) RETURNING id''',(key,)).fetchone()[0]
        retry.record(self.conn,rid,7)
        self.assertIsNone(retry.offer(self.conn,self.user,rid))
        with self.pool.connection() as conn,self.assertRaises(self.stub.ChatError):
            retry.claim(conn,self.user,key,'4',1,uuid4(),PROTOCOL)

    def test_concurrency_limit_is_not_bypassed(self):
        self.grant()
        for _ in range(2):
            self.conn.execute("INSERT INTO chat_requests(user_id,family_id,request_id,status,original_message,lease_token,lease_expires_at) VALUES(1,2,%s,'processing','other',%s,clock_timestamp()+interval '120 seconds')",(uuid4(),uuid4()))
        with self.assertRaises(self.stub.ChatError) as caught:self.claim()
        self.assertEqual(caught.exception.code,'CHAT_CONCURRENCY_LIMITED')
        self.assertEqual(retry.offer(self.conn,self.user,self.rid)['attempt'],1)

    def test_same_logical_identity_quota_and_no_ad_count_on_failure(self):
        import ai_budget
        self.grant();self.claim()
        self.assertEqual(self.conn.execute('SELECT request_id,request_fingerprint,ad_counted FROM chat_requests').fetchone(),(self.key,digest('4'),False))
        self.conn.execute("INSERT INTO ai_provider_calls VALUES(1,'development',1,'settled',current_date,date_trunc('month',current_date)),(1,'development',1,'unknown',current_date,date_trunc('month',current_date))")
        day,month=self.conn.execute("SELECT current_date,date_trunc('month',current_date)::date").fetchone()
        self.assertEqual(ai_budget.quota_usage(self.conn,'development',1,day,month),(1,1))
        import chat_ads
        from datetime import datetime,timedelta,timezone
        now=datetime.now(timezone.utc)
        policy={'version':2,'mode':'test','effective_at':now-timedelta(days=1),'now':now,'frequency':2}
        self.conn.execute("UPDATE chat_requests SET status='completed',final_response='{}',completed_at=clock_timestamp(),ad_environment='development',ad_policy_version=2")
        chat_ads._sync(self.conn,self.user,'development',policy)
        chat_ads._sync(self.conn,self.user,'development',policy)
        self.assertEqual(self.conn.execute('SELECT completed_count,cycle_count FROM ad_user_state').fetchone(),(1,1))

    def test_failure_and_proof_share_transaction_and_fence(self):
        from tests.test_chat_service import load_chat_service
        chat=load_chat_service();chat.pool=self.pool
        token=uuid4()
        self.conn.execute("UPDATE chat_requests SET status='processing',error_payload=NULL,error_http_status=NULL,completed_at=NULL,lease_token=%s,lease_expires_at=clock_timestamp()+interval '120 seconds'",(token,))
        error=chat.ChatError(502,'AI_UNAVAILABLE','synthetic')
        error.safe_retry_revision=7;error.safe_retry_user=self.user
        with patch.object(retry,'record',side_effect=RuntimeError('synthetic write failure')):
            with self.assertRaises(RuntimeError):chat._mark_failed(self.rid,token,error)
        self.assertEqual(self.conn.execute('SELECT status,safe_retry_metadata FROM chat_requests').fetchone(),('processing',None))
        self.assertFalse(chat._mark_failed(self.rid,uuid4(),error))
        self.assertTrue(chat._mark_failed(self.rid,token,error))
        self.assertEqual(error.detail()['safe_retry']['attempt'],1)
        self.assertIsNone(self.conn.execute('SELECT ad_environment FROM chat_requests').fetchone()[0])
