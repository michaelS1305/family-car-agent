"""Offline-only transport lifecycle tests. No provider or live database access."""
import os
import unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import chat_recovery as recovery


class RecoveryUnitTests(unittest.TestCase):
    def test_timestamp_and_fingerprint(self):
        self.assertEqual(recovery.timestamp('2026-12-05T10:00:00+02:00'),recovery.timestamp('2026-12-05T08:00:00Z'))
        with self.assertRaises(ValueError): recovery.timestamp('2026-12-05T08:00:00')
        self.assertEqual(recovery.digest('שלום'),recovery.digest('שלום'))
        self.assertNotEqual(recovery.digest('שלום'),recovery.digest('שלום!'))
        self.assertEqual(len(recovery.digest('שלום')),32)


@unittest.skipUnless(os.getenv('FCA_CHAT_LOCAL_POSTGRES')=='1','Explicit local chat PostgreSQL opt-in required')
class RecoveryPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the verified synthetic predecessor, not fixture-created new columns.
        from tests import test_agent_postgres as fixture
        fixture.TCP=True;fixture.PORT=5432 if os.getenv('FCA_CHAT_LOCAL_CONTAINER')=='1' else 55484
        fixture.DSN=f'postgresql://micha@127.0.0.1:{fixture.PORT}/fca_agent_simplified_test'
        import psycopg
        # Reset only this dedicated synthetic fixture; verify identity before SQL.
        with psycopg.connect(fixture.DSN,autocommit=True,connect_timeout=5) as local:
            assert local.info.host=='127.0.0.1' and local.info.port in (5432,55484)
            assert local.execute("SELECT current_database(),current_setting('server_version_num')::int/10000").fetchone()==('fca_agent_simplified_test',17)
            local.execute('DROP SCHEMA IF EXISTS public CASCADE;DROP SCHEMA IF EXISTS auth CASCADE;CREATE SCHEMA public')
        cls.fixture=fixture.AgentPostgresTests
        cls.fixture.setUpClass()
        cls.conn=cls.fixture.conn;cls.pg=cls.fixture.pg;cls.dsn=fixture.DSN
        cls.conn.execute("ALTER TABLE chat_requests ADD CONSTRAINT chat_requests_message_check CHECK(char_length(btrim(original_message)) BETWEEN 1 AND 4000)")
        cls.conn.execute("ALTER TABLE chat_requests ALTER COLUMN original_message SET NOT NULL")
        baseline=(Path(__file__).parents[2]/'supabase/schema_baseline/current_schema.sql').read_text()
        state_check=next(line for line in baseline.splitlines() if 'ADD CONSTRAINT "chat_requests_state_check"' in line)
        cls.conn.execute(state_check)
        cls.conn.execute((Path(__file__).parents[2]/'supabase/manual_migrations/2026120501_chat_history_recovery.sql').read_text())
        class Pool:
            @contextmanager
            def connection(self):
                with cls.pg.connect(cls.dsn) as conn: yield conn
        cls.pool=Pool()

    @classmethod
    def tearDownClass(cls): cls.fixture.tearDownClass()

    def setUp(self):
        f=self.fixture(methodName='test_migration_permissions_and_expiry_constraint')
        f.setUp();self.user=f.user;self.f=f

    def insert(self,age=0,state='processing',text='synthetic',lease=-1):
        request=uuid4();token=uuid4()
        row=self.conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,original_message,
            status,lease_token,lease_expires_at,created_at,final_response,completed_at)
            VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp()+(%s*interval '1 second'),
            clock_timestamp()-(%s*interval '1 second'),%s::jsonb,CASE WHEN %s='completed' THEN now() END) RETURNING id''',
            (request,self.user.user_id,self.user.family_id,text,state,token,lease,age,
             '{"status":"completed","private":"synthetic"}' if state=='completed' else None,state)).fetchone()[0]
        return row,request,token

    def test_week_pagination_and_cards(self):
        ids=[]
        for i in range(113):
            rid,key,_=self.insert(state='completed')
            self.conn.execute("INSERT INTO conversation_messages(user_id,role,content,created_at,chat_request_id) VALUES(%s,'assistant','synthetic',%s,%s)",(self.user.user_id,datetime.now(timezone.utc).isoformat(),rid));ids.append(key)
        old,key,_=self.insert(age=8*86400,state='completed')
        self.conn.execute("INSERT INTO conversation_messages(user_id,role,content,created_at,chat_request_id) VALUES(%s,'user','old',%s,%s)",(self.user.user_id,(datetime.now(timezone.utc)-timedelta(days=8)).isoformat(),old))
        rows=[];cursor=None
        while True:
            page=recovery.history(self.pool,self.user,cursor);rows+=page['messages'];cursor=page['next_cursor']
            if not cursor:break
        self.assertEqual(len(rows),113);self.assertEqual(len({r['message_id'] for r in rows}),113)
        self.assertNotIn(str(key),[r['request_id'] for r in rows])

    def test_absent_lookup_fences_late_send(self):
        key=uuid4();r=recovery.inspect_request(self.pool,self.user,key)
        self.assertEqual(r['response']['recovery_receipt'],'closed_without_execution')
        self.assertEqual(recovery.inspect_request(self.pool,self.user,key)['state'],'settled')
        with self.pool.connection() as conn:
            with self.assertRaises(Exception): recovery.admission(conn,self.user,key,'different',datetime.now(timezone.utc).isoformat(),recovery.PROTOCOL)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_requests WHERE request_id=%s',(key,)).fetchone()[0],1)

    def test_cached_claim_starts_root_transaction_and_keeps_original_result(self):
        from tests.test_chat_service import load_chat_service
        from deletion_gate import require_user
        chat = load_chat_service()
        chat.pool, chat.require_user = self.pool, require_user
        rid, key, token = self.insert(state='completed')
        message, response = self.conn.execute('SELECT original_message,final_response FROM chat_requests WHERE id=%s', (rid,)).fetchone()
        original = self.pg.Connection.transaction
        states = []
        def transaction(conn, *args, **kwargs):
            states.append(conn.info.transaction_status)
            return original(conn, *args, **kwargs)
        with patch.object(self.pg.Connection, 'transaction', transaction), patch('chat_recovery.enabled', return_value=False):
            result = chat._claim_request(self.user, key, message, token)
        self.assertEqual(states, [self.pg.pq.TransactionStatus.IDLE])
        self.assertEqual(result, {'outcome': 'completed', 'response': response})

    def test_production_shaped_old_processing(self):
        rid,key,_=self.insert(age=61354)
        self.conn.execute('UPDATE chat_requests SET processing_attempts=2 WHERE id=%s',(rid,))
        result=recovery.inspect_request(self.pool,self.user,key)
        self.assertEqual(result['response']['recovery_receipt'],'closed_without_execution')
        self.assertEqual(self.conn.execute('SELECT status,processing_attempts FROM chat_requests WHERE id=%s',(rid,)).fetchone(),('completed',2))

    def test_active_lease_not_closed(self):
        _,key,_=self.insert(age=4000,lease=60)
        self.assertEqual(recovery.inspect_request(self.pool,self.user,key)['state'],'processing')

    def test_retention_fingerprint_and_replay(self):
        rid,key,_=self.insert(age=31*86400,state='completed',text='synthetic private')
        with patch.dict(os.environ,FCA_CHAT_RECOVERY_V2='true'):recovery.maintain(self.pool)
        row=self.conn.execute('SELECT original_message,request_fingerprint,content_removed_at,final_response FROM chat_requests WHERE id=%s',(rid,)).fetchone()
        self.assertIsNone(row[0]);self.assertEqual(bytes(row[1]),recovery.digest('synthetic private'));self.assertIsNotNone(row[2]);self.assertNotIn('private',str(row[3]))
        with self.pool.connection() as conn:
            result=recovery.admission(conn,self.user,key,'synthetic private',None,None)
            self.assertEqual(result['recovery_receipt'],'completed')

    def test_start_policy_and_future(self):
        from chat_service import ChatError
        for started,protocol in [(None,None),((datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),recovery.PROTOCOL)]:
            with self.pool.connection() as conn:
                with self.assertRaises(ChatError):recovery.admission(conn,self.user,uuid4(),'synthetic',started,protocol)
        key=uuid4()
        with self.pool.connection() as conn:
            result=recovery.admission(conn,self.user,key,'synthetic',(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat(),recovery.PROTOCOL)
            self.assertEqual(result['recovery_receipt'],'closed_without_execution')

    def test_concurrent_absent_lookup(self):
        key=uuid4()
        with ThreadPoolExecutor(4) as executor:results=list(executor.map(lambda _:recovery.inspect_request(self.pool,self.user,key),range(4)))
        self.assertTrue(all(r['state']=='settled' for r in results))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_requests WHERE request_id=%s',(key,)).fetchone()[0],1)

    def test_timezone_preflight_trigger_and_immutable_fingerprint(self):
        rid,_,_=self.insert()
        with self.assertRaises(self.pg.Error):self.conn.execute("UPDATE chat_requests SET original_message='changed' WHERE id=%s",(rid,))
        with self.assertRaises(self.pg.Error):self.conn.execute("INSERT INTO conversation_messages(user_id,role,content,created_at,chat_request_id) VALUES(%s,'user','test','2026-12-05T10:00:00',%s)",(self.user.user_id,rid))

    def test_claim_closed_never_starts_provider_or_changes_attempts(self):
        import chat_service
        key=uuid4()
        recovery.inspect_request(self.pool,self.user,key)
        with patch.dict(os.environ,FCA_CHAT_RECOVERY_V2='true'),patch.object(chat_service,'pool',self.pool):
            with self.assertRaises(chat_service.ChatError):
                chat_service._claim_request(self.user,key,'different',uuid4(),started_at=datetime.now(timezone.utc).isoformat(),recovery_protocol=recovery.PROTOCOL)
        self.assertEqual(self.conn.execute('SELECT status,processing_attempts FROM chat_requests WHERE request_id=%s',(key,)).fetchone(),('completed',1))

    def test_original_start_and_deadline_are_immutable(self):
        import chat_service
        key=uuid4();began=datetime.now(timezone.utc)-timedelta(minutes=59)
        with patch.dict(os.environ,FCA_CHAT_RECOVERY_V2='true'),patch.object(chat_service,'pool',self.pool):
            claim=chat_service._claim_request(self.user,key,'synthetic',uuid4(),started_at=began.isoformat(),recovery_protocol=recovery.PROTOCOL)
            initial=self.conn.execute('SELECT client_started_at,retry_until FROM chat_requests WHERE id=%s',(claim['id'],)).fetchone()
            self.conn.execute("UPDATE chat_requests SET lease_expires_at=now()-interval '1 second' WHERE id=%s",(claim['id'],))
            chat_service._claim_request(self.user,key,'synthetic',uuid4(),started_at=(began+timedelta(days=10)).isoformat(),recovery_protocol=recovery.PROTOCOL)
            self.assertEqual(initial,self.conn.execute('SELECT client_started_at,retry_until FROM chat_requests WHERE id=%s',(claim['id'],)).fetchone())
            self.assertEqual(initial,(began,began+timedelta(hours=1)))

    def test_active_transaction_serializes_closure_and_committed_evidence_survives(self):
        from threading import Event
        rid,key,token=self.insert(age=4000)
        locked=Event();release=Event()
        def writer():
            with self.pool.connection() as conn:
                conn.execute('SELECT id FROM chat_requests WHERE id=%s FOR SHARE',(rid,))
                locked.set();self.assertTrue(release.wait(5))
                conn.execute("INSERT INTO chat_tool_actions(chat_request_id,action_type,arguments,status,result,lease_token_at_execution) VALUES(%s,'create_reservation','{}','completed','{\"success\":true,\"code\":\"OK\"}',%s)",(rid,token))
        with ThreadPoolExecutor(2) as executor:
            active=executor.submit(writer);self.assertTrue(locked.wait(5))
            close=executor.submit(recovery.inspect_request,self.pool,self.user,key)
            self.assertFalse(close.done());release.set();active.result(5)
            self.assertEqual(close.result(5)['response']['recovery_receipt'],'completed')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions WHERE chat_request_id=%s',(rid,)).fetchone()[0],1)

    def test_closure_rolls_back_and_fences_late_runtime(self):
        from chat_service import _check_attempt_on_connection,ChatLeaseLostError
        rid,key,token=self.insert(age=4000)
        with self.assertRaises(RuntimeError):
            with self.pool.connection() as conn:
                row=conn.execute('SELECT id,request_id,status,created_at,lease_expires_at,final_response FROM chat_requests WHERE id=%s FOR UPDATE',(rid,)).fetchone()
                recovery.settle_locked(conn,self.user,row)
                raise RuntimeError('synthetic rollback')
        self.assertEqual(self.conn.execute('SELECT status FROM chat_requests WHERE id=%s',(rid,)).fetchone()[0],'processing')
        recovery.inspect_request(self.pool,self.user,key)
        with self.pool.connection() as conn:
            with self.assertRaises(ChatLeaseLostError):_check_attempt_on_connection(conn,rid,token)

    def test_retention_context_revision_and_no_financial_mutation(self):
        import ai_budget
        rid,_,token=self.insert(age=31*86400)
        call=uuid4()
        with self.pool.connection() as conn:ai_budget.reserve(conn,'development',rid,token,call,1000000)
        ai_budget.dispatched(self.pool,call);ai_budget.finish(self.pool,call)
        self.conn.execute("INSERT INTO chat_context(user_id,family_id,context,revision,updated_at) VALUES(%s,%s,'{\"task\":\"synthetic\"}',7,now()-interval '31 days')",(self.user.user_id,self.user.family_id))
        before=self.conn.execute('SELECT count(*),sum(reserved_nano) FROM ai_provider_calls').fetchone()
        with patch.dict(os.environ,FCA_CHAT_RECOVERY_V2='true'):recovery.maintain(self.pool)
        self.assertEqual(self.conn.execute('SELECT context,revision FROM chat_context WHERE user_id=%s',(self.user.user_id,)).fetchone(),({},8))
        self.assertEqual(before,self.conn.execute('SELECT count(*),sum(reserved_nano) FROM ai_provider_calls').fetchone())
        self.assertEqual(self.conn.execute('SELECT state,reserved_nano,chat_request_id FROM ai_provider_calls WHERE call_id=%s',(call,)).fetchone(),('unknown',1000000,rid))
        with patch.dict(os.environ,FCA_CHAT_RECOVERY_V2='true'):recovery.maintain(self.pool)
        self.assertEqual(self.conn.execute('SELECT revision FROM chat_context WHERE user_id=%s',(self.user.user_id,)).fetchone()[0],8)

    def test_proposal_recovery_never_fabricates_message_or_repeats_preparation(self):
        rid,key,_=self.insert(age=4000)
        with self.pool.connection() as conn:
            self.f.proposals.scope(conn,self.user)
            proposal=self.f.proposals.prepare(conn,self.user,rid,{'action':'create_maintenance','vehicle_ref':str(self.f.vehicle),'description':'Synthetic task','temporal_ref':str(uuid4())},self.f.temporal)
        result=recovery.inspect_request(self.pool,self.user,key)
        self.assertEqual(result['response']['recovery_receipt'],'proposal_saved')
        self.assertEqual(result['response']['assistant_message']['content'],'')
        self.assertEqual(recovery.history(self.pool,self.user)['proposals'],[])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE origin_request_id=%s',(rid,)).fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance').fetchone()[0],0)

    def test_family_isolation_and_invalid_cursor(self):
        from dataclasses import replace
        from chat_service import ChatError
        _,key,_=self.insert(state='completed')
        with self.assertRaises(Exception):recovery.inspect_request(self.pool,replace(self.user,family_id=self.user.family_id+10000),key)
        with self.assertRaises(ChatError):recovery.history(self.pool,self.user,'not-a-cursor')

    def test_existing_business_atomicity_deletion_and_recovery_regression(self):
        # Existing real business-service checks against the migrated schema.
        for method in ('test_transaction_commit_and_retry','test_rollback_after_final_write',
                       'test_concurrent_confirmation_executes_once','test_account_scoped_cascade_and_context',
                       'test_deletion_gate_rejects_pending_deletion','test_deferred_failure_rolls_back_execution',
                       'test_account_deletion_exclusion_lock_fences_confirmation',
                       'test_effective_privileges_after_broad_default_grants',
                       'test_http_requires_authentication_and_structured_decisions',
                       'test_committed_evidence_restricts_parent_deletion_and_survives_rollback'):
            with self.subTest(method=method):
                case=self.fixture(methodName=method);case.setUp();getattr(case,method)()
